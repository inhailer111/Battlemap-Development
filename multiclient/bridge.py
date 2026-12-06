"""Thread-safe Qt bridge connecting MainWindow to the pure-Python multiclient server.

Lives 100% inside multiclient/ so the main desktop application requires zero direct coupling
to WebSockets, networking threads, or remote client protocol logic.
"""
from PySide6.QtCore import QObject, QPointF, QTimer, Signal
from PySide6.QtGui import QColor

from map_canvas.canvas_items import DoorWallItem, TokenItem
from map_canvas.overlays import Chalk, MoveCommand, ToggleDoorCommand
from multiclient.protocol import DEFAULT_PORT, generate_password
from multiclient.server import MultiClientServer
from multiclient.state_serializer import serialize_player_state_json


class MultiClientBridge(QObject):
    """Bridges MainWindow <-> MultiClientServer via Qt signals and diff-checked polling."""

    _actionSignal = Signal(str, str, dict)
    clientsChanged = Signal()
    serverStateChanged = Signal(bool)

    def __init__(self, main_window, parent=None):
        super().__init__(parent or main_window)
        self.main = main_window
        self._last_json = ""
        self.password = generate_password(6)
        self.port = DEFAULT_PORT

        self._actionSignal.connect(self._handle_action_on_main_thread)

        self.server = MultiClientServer(
            on_action=self._emit_action_threadsafe,
            on_clients_changed=self._emit_clients_threadsafe,
        )

        # Diff-checked state broadcaster (~8 Hz only while server is running & state actually changed!)
        self._sync_timer = QTimer(self)
        self._sync_timer.setInterval(125)
        self._sync_timer.timeout.connect(self.push_state_if_changed)

    def _emit_action_threadsafe(self, client_id: str, action: str, payload: dict):
        self._actionSignal.emit(client_id, action, dict(payload or {}))

    def _emit_clients_threadsafe(self):
        self.clientsChanged.emit()

    @property
    def is_running(self) -> bool:
        return self.server.is_running

    def start(self, port: int = None, password: str = None, host: str = "0.0.0.0"):
        if port is not None:
            self.port = int(port)
        if password is not None:
            self.password = str(password).strip()
        snap = serialize_player_state_json(self.main)
        self._last_json = snap
        self.server.set_latest_state(snap)
        _, bound_port = self.server.start(host=host, port=self.port, password=self.password)
        self.port = bound_port
        self._sync_timer.start()
        self.serverStateChanged.emit(True)
        self.clientsChanged.emit()
        return bound_port

    def stop(self):
        self._sync_timer.stop()
        self.server.stop()
        self._last_json = ""
        self.serverStateChanged.emit(False)
        self.clientsChanged.emit()

    def set_password(self, new_pw: str):
        self.password = str(new_pw or "").strip()
        self.server.set_password(self.password)

    def push_state_if_changed(self, force: bool = False):
        if not self.server.is_running:
            return
        try:
            snap = serialize_player_state_json(self.main)
        except Exception:
            return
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
            import json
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
                self.main.execute_dice_roll(formula, label=lbl)
                summary = self.main.roll_history[-1] if self.main.roll_history else f"{lbl} rolled {formula}"
                self.server.broadcast_event({"type": "roll", "summary": str(summary)})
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
