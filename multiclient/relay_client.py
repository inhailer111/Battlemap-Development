"""Pure standard-library outbound WebSocket (ws:// and wss://) client for hosting via an InfinityGrid Relay Server.

Exposes the exact same thread-safe API as MultiClientServer so MultiClientBridge can switch
seamlessly between Local LAN / UPnP hosting and Online Relay hosting with zero desktop coupling.
"""
import asyncio
import base64
import json
import os
import ssl
import struct
import threading
import urllib.parse
from typing import Callable, Dict, Optional, Tuple

from multiclient.protocol import ClientSession, check_action_allowed
from multiclient.server import _read_ws_frame


def _encode_client_ws_frame(payload: bytes, opcode: int = 0x1) -> bytes:
    """RFC-6455 masked client-to-server WebSocket frame."""
    mask = os.urandom(4)
    header = bytearray()
    header.append(0x80 | (opcode & 0x0F))
    n = len(payload)
    if n < 126:
        header.append(0x80 | n)
    elif n < 65536:
        header.append(0x80 | 126)
        header.extend(struct.pack("!H", n))
    else:
        header.append(0x80 | 127)
        header.extend(struct.pack("!Q", n))
    masked = bytes(payload[i] ^ mask[i & 3] for i in range(n))
    return bytes(header) + mask + masked


def parse_relay_url(raw_url: str) -> Tuple[bool, str, int, str, str]:
    """Normalize any user-entered relay URL (https://..., http://..., wss://..., ws://..., host:port).

    Returns (use_tls, host, port, ws_host_path, http_public_base).
    """
    u = str(raw_url or "").strip().rstrip("/")
    if not u:
        raise ValueError("Relay Server URL cannot be empty.")
    if "://" not in u:
        u = ("http://" if u.startswith(("localhost", "127.")) else "https://") + u
    p = urllib.parse.urlsplit(u)
    scheme = p.scheme.lower()
    use_tls = scheme in ("https", "wss")
    host = p.hostname or ""
    if not host:
        raise ValueError(f"Invalid Relay Server URL: {raw_url}")
    port = p.port or (443 if use_tls else 80)
    base_path = p.path.rstrip("/")
    ws_path = f"{base_path}/ws/host"
    http_scheme = "https" if use_tls else "http"
    default_port = (port == 443 and use_tls) or (port == 80 and not use_tls)
    host_port = host if default_port else f"{host}:{port}"
    public_base = f"{http_scheme}://{host_port}{base_path}"
    return use_tls, host, port, ws_path, public_base


class RelayHostClient:
    """Thread-safe outbound relay transport mirroring MultiClientServer's API."""

    def __init__(
        self,
        on_action: Optional[Callable[[str, str, dict], None]] = None,
        on_clients_changed: Optional[Callable[[], None]] = None,
        on_disconnected: Optional[Callable[[str], None]] = None,
    ):
        self.on_action = on_action
        self.on_clients_changed = on_clients_changed
        self.on_disconnected = on_disconnected

        self._lock = threading.RLock()
        self._loop: Optional[asyncio.AbstractEventLoop] = None
        self._thread: Optional[threading.Thread] = None
        self._writer: Optional[asyncio.StreamWriter] = None
        self._running = False
        self._password = ""
        self._latest_state_json = "{}"
        self._sessions: Dict[str, ClientSession] = {}
        self.room_code = ""
        self.public_url = ""

    @property
    def is_running(self) -> bool:
        return self._running

    @property
    def password(self) -> str:
        with self._lock:
            return self._password

    def set_latest_state(self, state_json: str):
        with self._lock:
            self._latest_state_json = state_json

    def list_clients(self):
        with self._lock:
            return [s.to_public_dict() for s in self._sessions.values() if s.authenticated]

    def get_client(self, client_id: str) -> Optional[ClientSession]:
        with self._lock:
            return self._sessions.get(client_id)

    def _send_relay(self, obj: dict):
        loop = self._loop
        if loop is None or not loop.is_running():
            return
        frame = _encode_client_ws_frame(json.dumps(obj).encode("utf-8"), opcode=0x1)

        async def _tx():
            w = self._writer
            if w is not None:
                try:
                    w.write(frame)
                    await w.drain()
                except Exception:
                    pass

        asyncio.run_coroutine_threadsafe(_tx(), loop)

    def set_password(self, new_password: str):
        with self._lock:
            self._password = str(new_password or "").strip()
        self._send_relay({"type": "set_password", "password": self._password})

    def send_to_client(self, client_id: str, obj: dict):
        self._send_relay({"type": "send_to_client", "client_id": client_id, "payload": obj})

    def broadcast_state(self, state_json: str):
        self.set_latest_state(state_json)
        self._send_relay({"type": "broadcast_state", "state_json": state_json})

    def broadcast_event(self, event_obj: dict):
        self._send_relay({"type": "broadcast_event", "event": event_obj})

    def kick_client(self, client_id: str, reason: str = "Removed by GM"):
        with self._lock:
            self._sessions.pop(client_id, None)
        self._send_relay({"type": "kick_client", "client_id": client_id, "reason": reason})
        if callable(self.on_clients_changed):
            self.on_clients_changed()

    def update_permissions(self, client_id: str, **kwargs):
        with self._lock:
            sess = self._sessions.get(client_id)
            if sess is None:
                return
            for k in ("can_move_token", "can_toggle_doors", "can_draw_chalk", "can_roll_dice", "can_ping"):
                if k in kwargs:
                    setattr(sess, k, bool(kwargs[k]))
            if "owned_tokens" in kwargs:
                sess.owned_tokens = [str(x) for x in (kwargs["owned_tokens"] or [])]
            pub = sess.to_public_dict()
        self.send_to_client(client_id, {"type": "permissions", "session": pub})
        if callable(self.on_clients_changed):
            self.on_clients_changed()

    def update_all_permissions(self, **kwargs):
        updates = []
        with self._lock:
            for cid, sess in self._sessions.items():
                if not sess.authenticated:
                    continue
                for k in ("can_move_token", "can_toggle_doors", "can_draw_chalk", "can_roll_dice", "can_ping"):
                    if k in kwargs:
                        setattr(sess, k, bool(kwargs[k]))
                updates.append((cid, sess.to_public_dict()))
        for cid, pub in updates:
            self.send_to_client(cid, {"type": "permissions", "session": pub})
        if callable(self.on_clients_changed):
            self.on_clients_changed()

    def connect(self, relay_url: str, password: str = "", room_code: str = "") -> Tuple[str, str]:
        """Connect outbound to `relay_url`, register a room, and return (room_code, public_join_url)."""
        if self._running:
            return self.room_code, self.public_url
        use_tls, host, port, ws_path, public_base = parse_relay_url(relay_url)
        with self._lock:
            self._password = str(password or "").strip()

        ready_evt = threading.Event()
        err_holder = []

        def _runner():
            loop = asyncio.new_event_loop()
            asyncio.set_event_loop(loop)
            self._loop = loop
            try:
                loop.run_until_complete(
                    self._session_loop(use_tls, host, port, ws_path, public_base, room_code, ready_evt, err_holder)
                )
            except Exception as ex:
                if not ready_evt.is_set():
                    err_holder.append(ex)
                    ready_evt.set()
            finally:
                was_running = self._running
                self._running = False
                self._writer = None
                with self._lock:
                    self._sessions.clear()
                loop.close()
                self._loop = None
                if was_running and callable(self.on_clients_changed):
                    self.on_clients_changed()
                if was_running and callable(self.on_disconnected):
                    self.on_disconnected("Relay connection closed.")

        self._thread = threading.Thread(target=_runner, name="InfinityGrid-RelayClient", daemon=True)
        self._thread.start()
        ready_evt.wait(timeout=8.0)
        if err_holder:
            raise err_holder[0]
        if not self._running:
            raise ConnectionError(f"Timed out connecting to Relay Server at {relay_url}")
        return self.room_code, self.public_url

    async def _session_loop(self, use_tls, host, port, ws_path, public_base, req_room_code, ready_evt, err_holder):
        ssl_ctx = ssl.create_default_context() if use_tls else None
        reader, writer = await asyncio.wait_for(
            asyncio.open_connection(host, port, ssl=ssl_ctx, server_hostname=(host if use_tls else None)),
            timeout=6.0,
        )
        self._writer = writer
        ws_key = base64.b64encode(os.urandom(16)).decode("ascii")
        host_hdr = host if ((port == 443 and use_tls) or (port == 80 and not use_tls)) else f"{host}:{port}"
        req = (
            f"GET {ws_path} HTTP/1.1\r\n"
            f"Host: {host_hdr}\r\n"
            "Upgrade: websocket\r\n"
            "Connection: Upgrade\r\n"
            f"Sec-WebSocket-Key: {ws_key}\r\n"
            "Sec-WebSocket-Version: 13\r\n\r\n"
        ).encode("ascii")
        writer.write(req)
        await writer.drain()

        resp = await asyncio.wait_for(reader.readuntil(b"\r\n\r\n"), timeout=6.0)
        if b"101 " not in resp.split(b"\r\n", 1)[0]:
            raise ConnectionError("Relay server rejected WebSocket upgrade.")

        with self._lock:
            init_state = self._latest_state_json
            pw = self._password
        reg = json.dumps({
            "type": "host_register",
            "room_code": req_room_code,
            "password": pw,
            "initial_state": init_state,
        }).encode("utf-8")
        writer.write(_encode_client_ws_frame(reg, opcode=0x1))
        await writer.drain()

        # Wait for host_ready confirmation
        opcode, data = await asyncio.wait_for(_read_ws_frame(reader), timeout=6.0)
        if opcode != 0x1:
            raise ConnectionError("Relay server closed before confirming room.")
        ack = json.loads(data.decode("utf-8"))
        if ack.get("type") != "host_ready" or not ack.get("room_code"):
            raise ConnectionError(f"Unexpected relay response: {ack}")

        self.room_code = str(ack["room_code"])
        self.public_url = f"{public_base}/r/{self.room_code}"
        self._running = True
        ready_evt.set()

        # Main receive loop
        try:
            while self._running:
                opcode, data = await _read_ws_frame(reader)
                if opcode is None or opcode == 0x8:
                    break
                if opcode == 0x9:
                    writer.write(_encode_client_ws_frame(data, opcode=0xA))
                    await writer.drain()
                    continue
                if opcode != 0x1:
                    continue
                try:
                    msg = json.loads(data.decode("utf-8"))
                except Exception:
                    continue
                mtype = str(msg.get("type", ""))

                if mtype == "player_joined":
                    cid = str(msg.get("client_id", ""))
                    pname = str(msg.get("name", "Player"))
                    raddr = str(msg.get("remote_addr", "relay"))
                    sess = ClientSession(client_id=cid, name=pname, remote_addr=raddr, authenticated=True)
                    with self._lock:
                        self._sessions[cid] = sess
                        pub = sess.to_public_dict()
                    self.send_to_client(cid, {"type": "auth_ok", "session": pub})
                    if callable(self.on_clients_changed):
                        self.on_clients_changed()
                    if callable(self.on_action):
                        self.on_action(cid, "request_state", {})
                elif mtype == "player_left":
                    cid = str(msg.get("client_id", ""))
                    with self._lock:
                        self._sessions.pop(cid, None)
                    if callable(self.on_clients_changed):
                        self.on_clients_changed()
                elif mtype == "player_action":
                    cid = str(msg.get("client_id", ""))
                    action = str(msg.get("action", ""))
                    payload = msg.get("payload") or {}
                    with self._lock:
                        sess = self._sessions.get(cid)
                    err = check_action_allowed(sess, action, payload)
                    if err is not None:
                        self.send_to_client(cid, {"type": "error", "error": err})
                        continue
                    if callable(self.on_action):
                        self.on_action(cid, action, payload)
        finally:
            try:
                writer.close()
            except Exception:
                pass

    def stop(self):
        self._running = False
        loop = self._loop
        if loop is not None and loop.is_running():
            async def _close():
                w = self._writer
                if w is not None:
                    try:
                        w.write(_encode_client_ws_frame(b"", opcode=0x8))
                        await w.drain()
                        w.close()
                    except Exception:
                        pass
            asyncio.run_coroutine_threadsafe(_close(), loop)
        if self._thread is not None:
            self._thread.join(timeout=2.5)
            self._thread = None
        with self._lock:
            self._sessions.clear()
        self.room_code = ""
        self.public_url = ""
        if callable(self.on_clients_changed):
            self.on_clients_changed()
