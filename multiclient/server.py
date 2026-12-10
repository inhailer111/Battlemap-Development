"""Pure standard-library asyncio HTTP + RFC-6455 WebSocket host server for InfinityGrid Multi-Client.

Zero Qt imports and zero third-party pip dependencies. Runs cleanly inside a dedicated daemon
background thread and communicates with any host UI strictly via thread-safe callbacks.
"""
import asyncio
import base64
import hashlib
import json
import mimetypes
import struct
import threading
import uuid
from pathlib import Path
from typing import Callable, Dict, Optional, Tuple

from core.paths import IS_FROZEN, bundle_path
from multiclient.protocol import ClientSession, check_action_allowed, verify_password


WS_GUID = "258EAFA5-E914-47DA-95CA-C5AB0DC85B11"
STATIC_DIR = bundle_path("multiclient", "static") if IS_FROZEN else (Path(__file__).resolve().parent / "static")


def _ws_accept_key(key: str) -> str:
    digest = hashlib.sha1((key.strip() + WS_GUID).encode("utf-8")).digest()
    return base64.b64encode(digest).decode("ascii")


def _encode_ws_frame(payload: bytes, opcode: int = 0x1) -> bytes:
    header = bytearray()
    header.append(0x80 | (opcode & 0x0F))
    n = len(payload)
    if n < 126:
        header.append(n)
    elif n < 65536:
        header.append(126)
        header.extend(struct.pack("!H", n))
    else:
        header.append(127)
        header.extend(struct.pack("!Q", n))
    return bytes(header) + payload


async def _read_ws_frame(reader: asyncio.StreamReader) -> Tuple[Optional[int], bytes]:
    """Read one RFC-6455 WebSocket frame; returns (opcode, payload) or (None, b'') on EOF."""
    try:
        head = await reader.readexactly(2)
    except (asyncio.IncompleteReadError, ConnectionError, OSError):
        return None, b""
    b1, b2 = head[0], head[1]
    opcode = b1 & 0x0F
    masked = bool(b2 & 0x80)
    length = b2 & 0x7F
    if length == 126:
        length = struct.unpack("!H", await reader.readexactly(2))[0]
    elif length == 127:
        length = struct.unpack("!Q", await reader.readexactly(8))[0]
    if length > 4 * 1024 * 1024:
        return 0x8, b""  # reject oversized frame
    mask_key = await reader.readexactly(4) if masked else b""
    data = await reader.readexactly(length) if length > 0 else b""
    if masked and data:
        unmasked = bytearray(length)
        for i in range(length):
            unmasked[i] = data[i] ^ mask_key[i & 3]
        data = bytes(unmasked)
    return opcode, data


class MultiClientServer:
    """Thread-safe embedded HTTP + WebSocket server for remote browser Player Screens."""

    def __init__(
        self,
        on_action: Optional[Callable[[str, str, dict], None]] = None,
        on_clients_changed: Optional[Callable[[], None]] = None,
        state_provider: Optional[Callable[[], str]] = None,
    ):
        self.on_action = on_action
        self.on_clients_changed = on_clients_changed
        self.state_provider = state_provider

        self._lock = threading.RLock()
        self._loop: Optional[asyncio.AbstractEventLoop] = None
        self._thread: Optional[threading.Thread] = None
        self._server = None
        self._running = False
        self._host = "0.0.0.0"
        self._port = 0
        self._password = ""
        self._latest_state_json = "{}"
        self._sessions: Dict[str, ClientSession] = {}
        self._writers: Dict[str, asyncio.StreamWriter] = {}

    @property
    def is_running(self) -> bool:
        return self._running

    @property
    def bound_port(self) -> int:
        return self._port

    @property
    def password(self) -> str:
        with self._lock:
            return self._password

    def set_password(self, new_password: str):
        with self._lock:
            self._password = str(new_password or "").strip()

    def set_latest_state(self, state_json: str):
        with self._lock:
            self._latest_state_json = state_json

    def list_clients(self):
        with self._lock:
            return [s.to_public_dict() for s in self._sessions.values() if s.authenticated]

    def get_client(self, client_id: str) -> Optional[ClientSession]:
        with self._lock:
            return self._sessions.get(client_id)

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

    def start(self, host: str = "0.0.0.0", port: int = 8765, password: str = "") -> Tuple[str, int]:
        if self._running:
            return self._host, self._port
        with self._lock:
            self._host = host
            self._password = str(password or "").strip()

        ready_evt = threading.Event()
        err_holder = []

        def _runner():
            loop = asyncio.new_event_loop()
            asyncio.set_event_loop(loop)
            self._loop = loop
            try:
                srv = loop.run_until_complete(asyncio.start_server(self._handle_conn, host, port))
                self._server = srv
                sock = srv.sockets[0]
                self._port = int(sock.getsockname()[1])
                self._running = True
                ready_evt.set()
                loop.run_forever()
            except Exception as ex:
                err_holder.append(ex)
                ready_evt.set()
            finally:
                self._running = False
                try:
                    if self._server is not None:
                        self._server.close()
                        loop.run_until_complete(self._server.wait_closed())
                except Exception:
                    pass
                try:
                    pending = asyncio.all_tasks(loop)
                    for task in pending:
                        task.cancel()
                    if pending:
                        loop.run_until_complete(asyncio.gather(*pending, return_exceptions=True))
                except Exception:
                    pass
                loop.close()
                self._loop = None
                self._server = None

        self._thread = threading.Thread(target=_runner, name="InfinityGrid-MultiClient", daemon=True)
        self._thread.start()
        ready_evt.wait(timeout=5.0)
        if err_holder:
            raise err_holder[0]
        return self._host, self._port

    def stop(self):
        if not self._running and self._loop is None:
            return
        loop = self._loop
        if loop is not None and loop.is_running():
            async def _shutdown():
                with self._lock:
                    writers = list(self._writers.values())
                    self._writers.clear()
                    self._sessions.clear()
                for w in writers:
                    try:
                        w.write(_encode_ws_frame(b"", opcode=0x8))
                        await w.drain()
                        w.close()
                    except Exception:
                        pass
                if self._server is not None:
                    self._server.close()
                loop.stop()
            asyncio.run_coroutine_threadsafe(_shutdown(), loop)
        if self._thread is not None:
            self._thread.join(timeout=2.5)
            self._thread = None
        self._running = False
        if callable(self.on_clients_changed):
            self.on_clients_changed()

    def kick_client(self, client_id: str, reason: str = "Removed by GM"):
        loop = self._loop
        if loop is None or not loop.is_running():
            return
        async def _kick():
            with self._lock:
                w = self._writers.pop(client_id, None)
                self._sessions.pop(client_id, None)
            if w is not None:
                try:
                    msg = json.dumps({"type": "kicked", "reason": reason}).encode("utf-8")
                    w.write(_encode_ws_frame(msg, opcode=0x1))
                    w.write(_encode_ws_frame(b"", opcode=0x8))
                    await w.drain()
                    w.close()
                except Exception:
                    pass
            if callable(self.on_clients_changed):
                self.on_clients_changed()
        asyncio.run_coroutine_threadsafe(_kick(), loop)

    def send_to_client(self, client_id: str, obj: dict):
        loop = self._loop
        if loop is None or not loop.is_running():
            return
        frame = _encode_ws_frame(json.dumps(obj).encode("utf-8"), opcode=0x1)
        async def _send():
            with self._lock:
                w = self._writers.get(client_id)
            if w is not None:
                try:
                    w.write(frame)
                    await w.drain()
                except Exception:
                    pass
        asyncio.run_coroutine_threadsafe(_send(), loop)

    def broadcast_state(self, state_json: str):
        self.set_latest_state(state_json)
        loop = self._loop
        if loop is None or not loop.is_running():
            return
        frame = _encode_ws_frame(state_json.encode("utf-8"), opcode=0x1)
        async def _bcast():
            with self._lock:
                targets = [
                    (cid, w) for cid, w in self._writers.items()
                    if self._sessions.get(cid) and self._sessions[cid].authenticated
                ]
            dead = []
            for cid, w in targets:
                try:
                    w.write(frame)
                    await asyncio.wait_for(w.drain(), timeout=1.5)
                except Exception:
                    dead.append(cid)
            if dead:
                with self._lock:
                    for cid in dead:
                        self._writers.pop(cid, None)
                        self._sessions.pop(cid, None)
                if callable(self.on_clients_changed):
                    self.on_clients_changed()
        asyncio.run_coroutine_threadsafe(_bcast(), loop)

    def broadcast_event(self, event_obj: dict):
        loop = self._loop
        if loop is None or not loop.is_running():
            return
        frame = _encode_ws_frame(json.dumps(event_obj).encode("utf-8"), opcode=0x1)
        async def _bcast():
            dead = []
            with self._lock:
                targets = [
                    (cid, w) for cid, w in self._writers.items()
                    if self._sessions.get(cid) and self._sessions[cid].authenticated
                ]
            for cid, w in targets:
                try:
                    w.write(frame)
                    await asyncio.wait_for(w.drain(), timeout=1.5)
                except Exception:
                    dead.append(cid)
            if dead:
                with self._lock:
                    for cid in dead:
                        self._writers.pop(cid, None)
                        self._sessions.pop(cid, None)
                if callable(self.on_clients_changed):
                    self.on_clients_changed()
        asyncio.run_coroutine_threadsafe(_bcast(), loop)

    # ---- HTTP & WebSocket connection handler
    async def _handle_conn(self, reader: asyncio.StreamReader, writer: asyncio.StreamWriter):
        try:
            raw = await asyncio.wait_for(reader.readuntil(b"\r\n\r\n"), timeout=10.0)
        except Exception:
            try:
                writer.close()
            except Exception:
                pass
            return

        lines = raw.decode("iso-8859-1", errors="replace").split("\r\n")
        if not lines or not lines[0]:
            writer.close()
            return
        parts = lines[0].split(" ")
        if len(parts) < 2:
            writer.close()
            return
        method, path = parts[0].upper(), parts[1].split("?", 1)[0]
        headers = {}
        for line in lines[1:]:
            if ":" in line:
                k, v = line.split(":", 1)
                headers[k.strip().lower()] = v.strip()

        if headers.get("upgrade", "").lower() == "websocket" and path == "/ws":
            await self._handle_websocket(reader, writer, headers)
            return

        await self._handle_http(method, path, writer)

    async def _handle_http(self, method: str, path: str, writer: asyncio.StreamWriter):
        try:
            if method not in ("GET", "HEAD"):
                await self._send_http(writer, 405, "Method Not Allowed", b"Method Not Allowed", "text/plain")
                return
            if path == "/api/health":
                body = json.dumps({"ok": True, "app": "infinity-grid-multiclient"}).encode("utf-8")
                await self._send_http(writer, 200, "OK", body, "application/json")
                return

            rel = "index.html" if path in ("/", "/index.html") else path.lstrip("/")
            # Prevent directory traversal strictly inside multiclient/static/
            target = (STATIC_DIR / rel).resolve()
            if not str(target).startswith(str(STATIC_DIR.resolve())) or not target.is_file():
                await self._send_http(writer, 404, "Not Found", b"Not Found", "text/plain")
                return
            ctype, _ = mimetypes.guess_type(str(target))
            body = target.read_bytes() if method == "GET" else b""
            await self._send_http(writer, 200, "OK", body, ctype or "application/octet-stream")
        finally:
            try:
                writer.close()
            except Exception:
                pass

    async def _send_http(self, writer: asyncio.StreamWriter, code: int, status: str, body: bytes, ctype: str):
        resp = (
            f"HTTP/1.1 {code} {status}\r\n"
            f"Content-Type: {ctype}; charset=utf-8\r\n"
            f"Content-Length: {len(body)}\r\n"
            f"Cache-Control: no-store\r\n"
            f"Connection: close\r\n\r\n"
        ).encode("ascii") + body
        writer.write(resp)
        await writer.drain()

    async def _handle_websocket(self, reader: asyncio.StreamReader, writer: asyncio.StreamWriter, headers: dict):
        ws_key = headers.get("sec-websocket-key", "")
        if not ws_key:
            writer.close()
            return
        accept = _ws_accept_key(ws_key)
        handshake = (
            "HTTP/1.1 101 Switching Protocols\r\n"
            "Upgrade: websocket\r\n"
            "Connection: Upgrade\r\n"
            f"Sec-WebSocket-Accept: {accept}\r\n\r\n"
        ).encode("ascii")
        writer.write(handshake)
        await writer.drain()

        peer = writer.get_extra_info("peername")
        peer_str = f"{peer[0]}:{peer[1]}" if isinstance(peer, tuple) and len(peer) >= 2 else str(peer or "unknown")
        cid = uuid.uuid4().hex[:8]
        session = ClientSession(client_id=cid, name="Guest", remote_addr=peer_str, authenticated=False)

        with self._lock:
            self._sessions[cid] = session
            self._writers[cid] = writer

        try:
            while True:
                opcode, data = await _read_ws_frame(reader)
                if opcode is None or opcode == 0x8:
                    break
                if opcode == 0x9:  # Ping -> Pong
                    writer.write(_encode_ws_frame(data, opcode=0xA))
                    await writer.drain()
                    continue
                if opcode != 0x1:
                    continue
                try:
                    msg = json.loads(data.decode("utf-8"))
                except Exception:
                    continue
                mtype = str(msg.get("type", ""))
                if mtype == "auth":
                    pw = str(msg.get("password", ""))
                    pname = str(msg.get("name", "")).strip()[:28] or f"Player {cid[:4]}"
                    with self._lock:
                        ok = verify_password(self._password, pw)
                    if not ok:
                        err = json.dumps({"type": "auth_error", "error": "Incorrect session password."}).encode("utf-8")
                        writer.write(_encode_ws_frame(err, opcode=0x1))
                        await writer.drain()
                        continue
                    with self._lock:
                        session.authenticated = True
                        session.name = pname
                        pub = session.to_public_dict()
                        snap = self._latest_state_json
                    ack = json.dumps({"type": "auth_ok", "session": pub}).encode("utf-8")
                    writer.write(_encode_ws_frame(ack, opcode=0x1))
                    if snap and snap != "{}":
                        writer.write(_encode_ws_frame(snap.encode("utf-8"), opcode=0x1))
                    await writer.drain()
                    if callable(self.on_clients_changed):
                        self.on_clients_changed()
                    if callable(self.on_action):
                        self.on_action(cid, "request_state", {})
                    continue

                err_msg = check_action_allowed(session, mtype, msg)
                if err_msg is not None:
                    deny = json.dumps({"type": "error", "error": err_msg}).encode("utf-8")
                    writer.write(_encode_ws_frame(deny, opcode=0x1))
                    await writer.drain()
                    continue

                if callable(self.on_action):
                    self.on_action(cid, mtype, msg)
        except Exception:
            pass
        finally:
            with self._lock:
                was_auth = session.authenticated
                self._writers.pop(cid, None)
                self._sessions.pop(cid, None)
            try:
                writer.close()
            except Exception:
                pass
            if was_auth and callable(self.on_clients_changed):
                self.on_clients_changed()
