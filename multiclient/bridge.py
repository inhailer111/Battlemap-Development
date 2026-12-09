"""Thread-safe Qt bridge connecting MainWindow to Local LAN, Auto-UPnP, or Online Relay hosting.

Lives 100% inside multiclient/ so the main desktop application requires zero direct coupling
to WebSockets, UPnP, relay servers, or remote client protocol logic.
"""
import html as _html
import json
import os
import re
from PySide6.QtCore import QObject, QPointF, QTimer, Signal
from PySide6.QtGui import QColor

from map_canvas.canvas_items import DoorWallItem, TokenItem
from map_canvas.overlays import Chalk, MoveCommand, ToggleDoorCommand
from multiclient.protocol import DEFAULT_PORT, detect_lan_ip, generate_password
from multiclient.relay_client import RelayHostClient
from multiclient.server import MultiClientServer
from multiclient.state_serializer import compute_state_fingerprint, serialize_player_state_json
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

        # Diff-checked state broadcaster (~8 Hz only while hosting & state actually changed)
        self._sync_timer = QTimer(self)
        self._sync_timer.setInterval(125)
        self._sync_timer.timeout.connect(self.push_state_if_changed)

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

    def push_state_if_changed(self, force: bool = False):
        if not self.server.is_running:
            return
        # Zero main-thread CPU cost while hosting with no remote clients connected!
        if not force:
            sessions = self.server.list_sessions()
            if not any(s.authenticated for s in sessions):
                return
            # Avoid stuttering DM pan/zoom drags: push at half rate (~4 Hz) while navigating, full rate on settle
            if getattr(getattr(self.main, "view", None), "_is_navigating", False):
                self._nav_skip_tick = (self._nav_skip_tick + 1) % 2
                if self._nav_skip_tick != 0:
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

        if action == "ping":
            try:
                x, y = float(payload.get("x", 0.0)), float(payload.get("y", 0.0))
            except (TypeError, ValueError):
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
                        pts.append(QPointF(float(pt[0]), float(pt[1])))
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
            target = None
            for it in self.main.scene.items():
                if isinstance(it, TokenItem) and str(id(it)) == tok_id:
                    target = it
                    break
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
