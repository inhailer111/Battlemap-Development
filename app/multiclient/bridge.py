"""Thread-safe Qt bridge connecting MainWindow to Local LAN, Auto-UPnP, or Online Relay hosting.

Lives 100% inside multiclient/ so the main desktop application requires zero direct coupling
to WebSockets, UPnP, relay servers, or remote client protocol logic.
"""
import html as _html
import json
import math
import os
import re
from PySide6.QtCore import QObject, QPointF, Qt, QTimer, Signal
from PySide6.QtGui import QColor
from PySide6.QtWidgets import QMessageBox

from map_canvas.canvas_items import DoorWallItem, TokenItem
from map_canvas.overlays import Chalk, MoveCommand, ToggleDoorCommand
from multiclient.protocol import DEFAULT_PORT, detect_lan_ip, generate_password
from multiclient.relay_client import RelayHostClient
from multiclient.server import MultiClientServer
from multiclient.state_serializer import (
    compute_state_fingerprint, get_gm_live_camera_rect, get_player_camera_rect, serialize_player_state_json,
)
from multiclient.upnp import close_upnp_port, open_upnp_port


DEFAULT_RELAY_URL = os.environ.get("INFINITYGRID_RELAY_URL", "http://127.0.0.1:9000")


class MultiClientBridge(QObject):
    """Bridges MainWindow <-> Local/UPnP/Relay transports via Qt signals and diff-checked polling."""

    _actionSignal = Signal(str, str, dict)
    _disconnectedSignal = Signal(str)
    clientsChanged = Signal()
    serverStateChanged = Signal(bool)

    def __init__(self, main_window, parent=None):
        super().__init__(parent or main_window)
        self.main = main_window
        self._last_json = ""
        self._last_fp = None
        self._nav_skip_tick = 0
        self.password = generate_password(6)
        self.port = DEFAULT_PORT
        self.mode = "lan"  # "lan" | "upnp" | "relay"
        self.relay_url = DEFAULT_RELAY_URL
        self.join_url = ""
        self.local_url = ""
        self.status_note = ""
        self._upnp_mapping = None
        self._pending_approval_boxes = set()

        self._actionSignal.connect(self._handle_action_on_main_thread)
        self._disconnectedSignal.connect(self._handle_relay_disconnected)

        self.local_server = MultiClientServer(
            on_action=self._emit_action_threadsafe,
            on_clients_changed=self._emit_clients_threadsafe,
        )
        self.relay_client = RelayHostClient(
            on_action=self._emit_action_threadsafe,
            on_clients_changed=self._emit_clients_threadsafe,
            on_disconnected=lambda reason: self._disconnectedSignal.emit(reason),
        )
        # Active transport pointer (always exposes MultiClientServer's API)
        self.server = self.local_server

        # Diff-checked full state broadcaster (~8 Hz only while hosting & state actually changed)
        self._sync_timer = QTimer(self)
        self._sync_timer.setInterval(125)
        self._sync_timer.timeout.connect(self.push_state_if_changed)

        # Ultra-lightweight ~42 Hz real-time camera stream (75-byte packet on GM pan/zoom!)
        self._last_cam_sent = None
        self._pending_cam_flush = False
        self._pending_cam_force_follow = False
        self._cam_timer = QTimer(self)
        self._cam_timer.setSingleShot(True)
        self._cam_timer.setInterval(24)
        self._cam_timer.timeout.connect(self._flush_camera_realtime)

    def _emit_action_threadsafe(self, client_id: str, action: str, payload: dict):
        self._actionSignal.emit(client_id, action, dict(payload or {}))

    def _emit_clients_threadsafe(self):
        self.clientsChanged.emit()

    def _handle_relay_disconnected(self, reason: str):
        self._sync_timer.stop()
        self.status_note = reason
        self.serverStateChanged.emit(False)
        self.clientsChanged.emit()

    @property
    def is_running(self) -> bool:
        return self.server.is_running

    def start(self, port: int = None, password: str = None, host: str = "0.0.0.0", mode: str = None, relay_url: str = None):
        if mode is not None:
            self.mode = str(mode)
        if port is not None:
            self.port = int(port)
        if password is not None:
            self.password = str(password).strip()
        if relay_url is not None:
            self.relay_url = str(relay_url).strip()

        self.status_note = ""
        self._last_fp = compute_state_fingerprint(self.main)
        snap = serialize_player_state_json(self.main)
        self._last_json = snap

        if self.mode == "relay":
            self.server = self.relay_client
            self.relay_client.set_latest_state(snap)
            room_code, pub_url = self.relay_client.connect(self.relay_url, password=self.password)
            self.join_url = pub_url
            self.local_url = pub_url
            self.status_note = f"Connected to Online Relay (Room {room_code})."
            self._sync_timer.start()
            self.serverStateChanged.emit(True)
            self.clientsChanged.emit()
            return room_code

        # Local LAN or Direct Auto-UPnP
        self.server = self.local_server
        self.local_server.set_latest_state(snap)
        _, bound_port = self.local_server.start(host=host, port=self.port, password=self.password)
        self.port = bound_port
        lan_ip = detect_lan_ip()
        self.local_url = f"http://127.0.0.1:{bound_port}"
        self.join_url = f"http://{lan_ip}:{bound_port}"

        if self.mode == "upnp":
            mapping, err = open_upnp_port(lan_ip, bound_port)
            if mapping is not None:
                self._upnp_mapping = mapping
                self.join_url = f"http://{mapping.external_ip}:{mapping.external_port}"
                self.status_note = f"Router UPnP mapped TCP {mapping.external_port} → {lan_ip}:{bound_port}."
            else:
                self._upnp_mapping = None
                self.status_note = f"LAN active, but UPnP unavailable: {err}"
        else:
            self.status_note = f"Hosting on local Wi-Fi ({self.join_url})."

        self._sync_timer.start()
        self.serverStateChanged.emit(True)
        self.clientsChanged.emit()
        return bound_port

    def stop(self):
        self._sync_timer.stop()
        self._cam_timer.stop()
        self._last_cam_sent = None
        if self._upnp_mapping is not None:
            close_upnp_port(self._upnp_mapping)
            self._upnp_mapping = None
        if self.local_server.is_running:
            self.local_server.stop()
        if self.relay_client.is_running:
            self.relay_client.stop()
        self._last_json = ""
        self._last_fp = None
        self.join_url = ""
        self.status_note = ""
        self.serverStateChanged.emit(False)
        self.clientsChanged.emit()

    def set_password(self, new_pw: str):
        self.password = str(new_pw or "").strip()
        self.server.set_password(self.password)

    def send_whisper(self, client_id: str, message: str, sender: str = "GM") -> bool:
        """Send a private GM whisper to one specific connected Web Player Client."""
        if not self.server.is_running or not client_id:
            return False
        sess = self.server.get_client(client_id)
        if sess is None or not sess.authenticated:
            return False
        clean_msg = str(message or "").strip()[:500]
        if not clean_msg:
            return False
        self.server.send_to_client(client_id, {
            "type": "gm_whisper",
            "sender": str(sender or "GM"),
            "message": clean_msg,
        })
        if hasattr(self.main, "contagion_gm_dock"):
            safe_to = _html.escape(sess.name)
            safe_msg = _html.escape(clean_msg)
            html_card = (
                "<table width='100%' cellspacing='0' cellpadding='4' "
                "style='background-color:#241338; margin-top:4px; margin-bottom:4px;'>"
                "<tr><td width='4' bgcolor='#c084fc'></td><td style='padding-left:6px;'>"
                f"<span style='color:#d8b4fe; font-weight:bold;'>🔒 PRIVATE WHISPER &rarr; {safe_to}</span><br>"
                f"<span style='color:#f3e8ff;'>{safe_msg}</span>"
                "</td></tr></table>"
            )
            self.main.contagion_gm_dock._emit_result(html_card, f"Whispered to {sess.name}.")
        return True

    def push_camera_realtime(self, force: bool = False, flush: bool = False, force_follow: bool = False):
        """Schedule an immediate lightweight ~30 Hz camera update to all connected Web Players."""
        if not self.server.is_running:
            return
        if force or flush:
            self._pending_cam_flush = True
        if force_follow:
            self._pending_cam_force_follow = True
        if not self._cam_timer.isActive():
            self._flush_camera_realtime()
            self._cam_timer.start()

    def _flush_camera_realtime(self):
        if not self.server.is_running:
            self._pending_cam_flush = False
            self._pending_cam_force_follow = False
            return
        if not self.server.list_clients():
            self._pending_cam_flush = False
            self._pending_cam_force_follow = False
            return
        cam_r = get_player_camera_rect(self.main)
        if cam_r is None or cam_r.width() <= 1 or cam_r.height() <= 1:
            return
        cam_list = [
            round(cam_r.left(), 1), round(cam_r.top(), 1),
            round(cam_r.width(), 1), round(cam_r.height(), 1),
        ]
        gm_r = get_gm_live_camera_rect(self.main)
        gm_list = (
            [round(gm_r.left(), 1), round(gm_r.top(), 1), round(gm_r.width(), 1), round(gm_r.height(), 1)]
            if gm_r is not None and gm_r.width() > 1 and gm_r.height() > 1 else cam_list
        )
        flush = self._pending_cam_flush
        force_follow = self._pending_cam_force_follow
        self._pending_cam_flush = False
        self._pending_cam_force_follow = False
        sig = (cam_list, gm_list)
        if not flush and not force_follow and sig == self._last_cam_sent:
            return
        self._last_cam_sent = sig
        payload = {"type": "camera", "camera": cam_list, "gm_camera": gm_list}
        if force_follow:
            payload["force"] = True
        self.server.broadcast_event(payload)

    def push_state_if_changed(self, force: bool = False):
        if not self.server.is_running:
            return
        # Zero main-thread CPU cost while hosting with no remote clients connected,
        # and defer heavy full-state JSON pushes while GM is mid-zoom/pan (push_camera_realtime handles live camera!)
        if not force:
            if not self.server.list_clients():
                return
            if getattr(getattr(self.main, "view", None), "_is_navigating", False):
                return
            try:
                fp = compute_state_fingerprint(self.main)
                if fp == self._last_fp:
                    return
            except Exception:
                fp = None
        else:
            fp = None
        try:
            snap = serialize_player_state_json(self.main)
        except Exception:
            return
        if fp is not None:
            self._last_fp = fp
        if force or snap != self._last_json:
            self._last_json = snap
            self.server.broadcast_state(snap)

    # ---- Incoming remote player actions executed safely on the main Qt thread
    def _handle_action_on_main_thread(self, client_id: str, action: str, payload: dict):
        sess = self.server.get_client(client_id)
        if sess is None or not sess.authenticated:
            return

        if action == "request_state":
            snap = serialize_player_state_json(self.main)
            self._last_json = snap
            self.server.set_latest_state(snap)
            try:
                self.server.send_to_client(client_id, json.loads(snap))
            except Exception:
                pass
            return

        if action == "jump_to_gm":
            gm_r = get_gm_live_camera_rect(self.main) or get_player_camera_rect(self.main)
            if gm_r is not None and gm_r.width() > 1 and gm_r.height() > 1:
                gm_list = [
                    round(gm_r.left(), 1), round(gm_r.top(), 1),
                    round(gm_r.width(), 1), round(gm_r.height(), 1),
                ]
                self.server.send_to_client(client_id, {
                    "type": "gm_camera",
                    "camera": gm_list,
                })
            return

        if action == "ping":
            try:
                x, y = float(payload.get("x", 0.0)), float(payload.get("y", 0.0))
            except (TypeError, ValueError):
                return
            if not (math.isfinite(x) and math.isfinite(y)):
                return
            self.main.trigger_ping(QPointF(x, y), color="#38bdf8", label=sess.name)
            self.server.broadcast_event({"type": "ping", "x": x, "y": y, "color": "#38bdf8", "label": sess.name})
            return

        if action == "roll_dice":
            formula = str(payload.get("formula", "")).strip()[:48]
            if not formula:
                return
            extra = str(payload.get("label", "")).strip()[:32]
            lbl = f"{sess.name} ({extra})" if extra else sess.name
            if hasattr(self.main, "execute_dice_roll"):
                self.main.execute_dice_roll(
                    formula, label=lbl, player_roller=sess.name, roll_source="Web"
                )
                raw_sum = self.main.roll_history[-1] if self.main.roll_history else f"{lbl} rolled {formula}"
                summary = _html.unescape(re.sub(r"<[^>]+>", "", str(raw_sum))).strip()
                self.server.broadcast_event({"type": "roll", "summary": summary})
                self.push_state_if_changed(force=True)
            return

        if action == "roll_contagion_damage":
            wclass = str(payload.get("weapon_class", "")).strip()[:40]
            if not wclass:
                return
            try:
                flat_bonus = max(-5, min(10, int(payload.get("flat_bonus", 0) or 0)))
            except (TypeError, ValueError):
                flat_bonus = 0
            extra = str(payload.get("label", "")).strip()[:36]
            lbl = f"{sess.name} ({extra})" if extra else f"{sess.name} ({wclass})"
            if hasattr(self.main, "execute_contagion_damage_roll"):
                self.main.execute_contagion_damage_roll(
                    wclass,
                    flat_bonus=flat_bonus,
                    label=lbl,
                    player_roller=sess.name,
                    roll_source="Web",
                )
                raw_sum = self.main.roll_history[-1] if self.main.roll_history else f"{lbl} rolled {wclass} DMG"
                summary = _html.unescape(re.sub(r"<[^>]+>", "", str(raw_sum))).strip()
                self.server.broadcast_event({"type": "roll", "summary": summary})
                self.push_state_if_changed(force=True)
            return

        if action == "chalk":
            raw_pts = payload.get("pts") or []
            if not isinstance(raw_pts, list) or len(raw_pts) < 2:
                return
            pts = []
            for pt in raw_pts[:160]:
                if isinstance(pt, (list, tuple)) and len(pt) >= 2:
                    try:
                        px, py = float(pt[0]), float(pt[1])
                        if math.isfinite(px) and math.isfinite(py):
                            pts.append(QPointF(px, py))
                    except (TypeError, ValueError):
                        pass
            if len(pts) < 2:
                return
            col = QColor(str(payload.get("color", "#facc15")))
            if not col.isValid():
                col = QColor("#facc15")
            Chalk.strokes.append({"mode": "Pen", "color": col, "width": 3, "pts": pts})
            if len(Chalk.strokes) > 80:
                del Chalk.strokes[:-80]
            self.main.refresh_views()
            self.push_state_if_changed(force=True)
            return

        if action == "move_token":
            tok_id = str(payload.get("token_id", ""))
            try:
                nx, ny = float(payload.get("x", 0.0)), float(payload.get("y", 0.0))
            except (TypeError, ValueError):
                return
            if not (math.isfinite(nx) and math.isfinite(ny)):
                return
            target = None
            for it in list(TokenItem._instances):
                try:
                    if it.scene() is self.main.scene and str(id(it)) == tok_id:
                        target = it
                        break
                except RuntimeError:
                    TokenItem._instances.discard(it)
            if target is None:
                return
            old_pos = target.pos()
            new_pos = QPointF(nx, ny)
            self.main.undo.push(MoveCommand([(target, old_pos, new_pos)]))
            self.main.schedule_vision()
            self.push_state_if_changed(force=True)
            return

        if action == "toggle_door":
            door_id = str(payload.get("door_id", ""))
            target = None
            for it in self.main.scene.items():
                if isinstance(it, DoorWallItem) and it.interactive and str(id(it)) == door_id:
                    target = it
                    break
            if target is None:
                return
            self.main.undo.push(ToggleDoorCommand(target, on_change=self.main.schedule_vision))
            self.push_state_if_changed(force=True)
            return

        if action == "get_creator_options":
            from ui_docks.character_creator import serialize_creator_options
            opts = serialize_creator_options(self.main.ruleset_manager)
            self.server.send_to_client(client_id, {
                "type": "creator_options",
                "data": opts,
            })
            return

        if action == "create_character":
            from ui_docks.character_creator import build_character_record_from_payload
            rec = build_character_record_from_payload(
                payload,
                self.main.ruleset_manager,
                created_by=f"web:{sess.name}",
            )
            rec["approved"] = False
            saved = self.main.character_library.save_character(rec)
            cname = saved.get("name", "Unnamed")
            summary = self.main.character_library.summary_line(saved)
            self.main.statusBar().showMessage(
                f"Remote player {sess.name} submitted \"{cname}\" ({saved.get('ruleset', '')}) — awaiting DM approval."
            )
            if hasattr(self.main, "contagion_gm_dock"):
                safe_p = _html.escape(sess.name)
                safe_c = _html.escape(cname)
                safe_s = _html.escape(summary)
                self.main.contagion_gm_dock._emit_result(
                    "<table width='100%' cellspacing='0' cellpadding='4' "
                    "style='background-color:#13233a; margin-top:4px; margin-bottom:4px;'>"
                    "<tr><td width='4' bgcolor='#38bdf8'></td><td style='padding-left:6px;'>"
                    f"<span style='color:#7dd3fc; font-weight:bold;'>🧑 CHARACTER SUBMITTED ({safe_p})</span><br>"
                    f"<span style='color:#f8fafc;'><b>{safe_c}</b> — {safe_s}</span>"
                    "</td></tr></table>",
                    f"{sess.name} submitted {cname}.",
                )
            self.server.send_to_client(client_id, {
                "type": "character_result",
                "status": "pending",
                "char_id": saved.get("id", ""),
                "name": cname,
                "message": f"Submitted \"{cname}\" to the GM for approval!",
            })
            self._prompt_remote_character_approval(client_id, sess.name, saved)
            return

    def _prompt_remote_character_approval(self, client_id: str, player_name: str, rec: dict):
        """Non-blocking DM approval popup for characters submitted from LAN / UPnP / Relay Web Players."""
        summary = self.main.character_library.summary_line(rec)
        cname = rec.get("name", "Unnamed")
        box = QMessageBox(self.main)
        box.setWindowTitle("Remote Player Character Submission — DM Approval")
        box.setModal(False)
        box.setTextFormat(Qt.RichText)
        box.setText(
            f"<b>Remote player {_html.escape(player_name)} submitted a new character:</b><br><br>"
            f"<b>Name:</b> {_html.escape(cname)}<br>"
            f"<b>System:</b> {_html.escape(str(rec.get('ruleset', '')))}<br>"
            f"<b>Summary:</b> {_html.escape(summary)}<br><br>"
            f"How would you like to handle this character?"
        )
        b_spawn = box.addButton("Approve, Save && Spawn on Map", QMessageBox.AcceptRole)
        b_save = box.addButton("Approve && Save to Roster", QMessageBox.YesRole)
        box.addButton("Keep Pending in Roster", QMessageBox.RejectRole)
        box.setDefaultButton(b_spawn)

        def _on_done(_res):
            self._pending_approval_boxes.discard(box)
            clicked = box.clickedButton()
            if clicked == b_spawn:
                approved = self.main.character_library.approve_character(rec["id"]) or rec
                tok = self.main.spawn_character_record(approved)
                tok_id = str(id(tok)) if tok is not None else ""
                if tok_id and self.server.is_running:
                    cur_sess = self.server.get_client(client_id)
                    if cur_sess is not None:
                        owned = list(cur_sess.owned_tokens)
                        if tok_id not in owned:
                            owned.append(tok_id)
                            self.server.update_permissions(client_id, owned_tokens=owned)
                            self.clientsChanged.emit()
                self.push_state_if_changed(force=True)
                if self.server.is_running:
                    self.server.send_to_client(client_id, {
                        "type": "character_result",
                        "status": "spawned",
                        "char_id": approved.get("id", ""),
                        "token_id": tok_id,
                        "name": cname,
                        "message": f"GM approved & spawned \"{cname}\" on the map!",
                    })
            elif clicked == b_save:
                approved = self.main.character_library.approve_character(rec["id"]) or rec
                self.main.statusBar().showMessage(f"Approved & saved \"{cname}\" to DM Roster.")
                if self.server.is_running:
                    self.server.send_to_client(client_id, {
                        "type": "character_result",
                        "status": "saved",
                        "char_id": approved.get("id", ""),
                        "name": cname,
                        "message": f"GM approved & saved \"{cname}\" to the campaign roster!",
                    })
            else:
                if self.server.is_running:
                    self.server.send_to_client(client_id, {
                        "type": "character_result",
                        "status": "pending_kept",
                        "char_id": rec.get("id", ""),
                        "name": cname,
                        "message": f"\"{cname}\" was saved as pending in the GM's roster.",
                    })
            box.deleteLater()

        self._pending_approval_boxes.add(box)
        box.finished.connect(_on_done)
        box.open()
