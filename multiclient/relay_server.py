"""Standalone, zero-dependency multi-room HTTP + WebSocket Relay Server for InfinityGrid Tabletop.

Deploy this single module (alongside multiclient/static/) on Fly.io, Render, Railway, or any $5 VPS:
    python3 -m multiclient.relay_server --host 0.0.0.0 --port 9000

- Stores ZERO maps, accounts, or databases on disk (pure in-memory room forwarding).
- DMs connect outbound to /ws/host and receive a shareable room link: https://<host>/r/<ROOM_CODE>
- Players open https://<host>/r/<ROOM_CODE> in any browser and connect to /ws?room=<ROOM_CODE>
"""
import argparse
import asyncio
import json
import mimetypes
import os
import threading
import urllib.parse
import uuid
from dataclasses import dataclass, field
from pathlib import Path
from typing import Dict, Optional, Tuple

from multiclient.protocol import generate_password, verify_password
from multiclient.server import STATIC_DIR, _encode_ws_frame, _read_ws_frame, _ws_accept_key


@dataclass
class RelayRoom:
    code: str
    password: str
    host_writer: asyncio.StreamWriter
    latest_state_json: str = "{}"
    players: Dict[str, asyncio.StreamWriter] = field(default_factory=dict)
    player_names: Dict[str, str] = field(default_factory=dict)


class RelayServer:
    """In-memory multi-room WebSocket & static asset relay server."""

    def __init__(self, static_dir: Path = STATIC_DIR):
        self.static_dir = Path(static_dir)
        self.rooms: Dict[str, RelayRoom] = {}
        self._loop: Optional[asyncio.AbstractEventLoop] = None
        self._thread: Optional[threading.Thread] = None
        self._server = None
        self._port = 0
        self._running = False

    @property
    def bound_port(self) -> int:
        return self._port

    @property
    def is_running(self) -> bool:
        return self._running

    def start_background(self, host: str = "127.0.0.1", port: int = 0) -> Tuple[str, int]:
        """Start the relay server in a background daemon thread (useful for local testing)."""
        if self._running:
            return host, self._port
        ready = threading.Event()
        err = []

        def _run():
            loop = asyncio.new_event_loop()
            asyncio.set_event_loop(loop)
            self._loop = loop
            try:
                srv = loop.run_until_complete(asyncio.start_server(self._handle_conn, host, port))
                self._server = srv
                self._port = int(srv.sockets[0].getsockname()[1])
                self._running = True
                ready.set()
                loop.run_forever()
            except Exception as ex:
                err.append(ex)
                ready.set()
            finally:
                self._running = False
                try:
                    if self._server is not None:
                        self._server.close()
                        loop.run_until_complete(self._server.wait_closed())
                except Exception:
                    pass
                pending = asyncio.all_tasks(loop)
                for t in pending:
                    t.cancel()
                if pending:
                    loop.run_until_complete(asyncio.gather(*pending, return_exceptions=True))
                loop.close()
                self._loop = None
                self._server = None

        self._thread = threading.Thread(target=_run, name="InfinityGrid-Relay", daemon=True)
        self._thread.start()
        ready.wait(timeout=5.0)
        if err:
            raise err[0]
        return host, self._port

    def stop(self):
        loop = self._loop
        if loop is not None and loop.is_running():
            async def _halt():
                for room in list(self.rooms.values()):
                    for pw in list(room.players.values()):
                        try:
                            pw.close()
                        except Exception:
                            pass
                    try:
                        room.host_writer.close()
                    except Exception:
                        pass
                self.rooms.clear()
                if self._server is not None:
                    self._server.close()
                loop.stop()
            asyncio.run_coroutine_threadsafe(_halt(), loop)
        if self._thread is not None:
            self._thread.join(timeout=2.5)
            self._thread = None
        self._running = False

    async def _send_json(self, writer: asyncio.StreamWriter, obj: dict):
        try:
            writer.write(_encode_ws_frame(json.dumps(obj).encode("utf-8"), opcode=0x1))
            await writer.drain()
        except Exception:
            pass

    async def _send_raw_text(self, writer: asyncio.StreamWriter, text: str):
        try:
            writer.write(_encode_ws_frame(text.encode("utf-8"), opcode=0x1))
            await writer.drain()
        except Exception:
            pass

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
        method = parts[0].upper()
        parsed = urllib.parse.urlsplit(parts[1])
        path = parsed.path
        qs = urllib.parse.parse_qs(parsed.query)

        headers = {}
        for line in lines[1:]:
            if ":" in line:
                k, v = line.split(":", 1)
                headers[k.strip().lower()] = v.strip()

        if headers.get("upgrade", "").lower() == "websocket":
            ws_key = headers.get("sec-websocket-key", "")
            if not ws_key:
                writer.close()
                return
            handshake = (
                "HTTP/1.1 101 Switching Protocols\r\n"
                "Upgrade: websocket\r\n"
                "Connection: Upgrade\r\n"
                f"Sec-WebSocket-Accept: {_ws_accept_key(ws_key)}\r\n\r\n"
            ).encode("ascii")
            writer.write(handshake)
            await writer.drain()

            if path == "/ws/host":
                await self._handle_host_ws(reader, writer)
            elif path == "/ws":
                room_code = (qs.get("room") or [""])[0].strip().upper()
                await self._handle_player_ws(reader, writer, room_code)
            else:
                writer.close()
            return

        await self._handle_http(method, path, writer)

    async def _handle_http(self, method: str, path: str, writer: asyncio.StreamWriter):
        try:
            if method not in ("GET", "HEAD"):
                await self._send_http(writer, 405, "Method Not Allowed", b"Method Not Allowed", "text/plain")
                return
            if path == "/api/health":
                body = json.dumps({
                    "ok": True,
                    "app": "infinity-grid-relay",
                    "rooms": len(self.rooms),
                }).encode("utf-8")
                await self._send_http(writer, 200, "OK", body, "application/json")
                return

            # Serve index.html for root AND /r/<ROOM_CODE> join links!
            if path in ("/", "/index.html") or path.startswith("/r/"):
                rel = "index.html"
            else:
                rel = path.lstrip("/")
            target = (self.static_dir / rel).resolve()
            if not str(target).startswith(str(self.static_dir.resolve())) or not target.is_file():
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

    async def _handle_host_ws(self, reader: asyncio.StreamReader, writer: asyncio.StreamWriter):
        room: Optional[RelayRoom] = None
        try:
            while True:
                opcode, data = await _read_ws_frame(reader)
                if opcode is None or opcode == 0x8:
                    break
                if opcode == 0x9:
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

                if mtype == "host_register":
                    req_code = str(msg.get("room_code", "")).strip().upper()[:12]
                    code = req_code if (req_code and req_code not in self.rooms) else generate_password(6)
                    while code in self.rooms:
                        code = generate_password(6)
                    pw = str(msg.get("password", "")).strip()
                    room = RelayRoom(code=code, password=pw, host_writer=writer)
                    if isinstance(msg.get("initial_state"), str) and msg["initial_state"]:
                        room.latest_state_json = msg["initial_state"]
                    self.rooms[code] = room
                    await self._send_json(writer, {"type": "host_ready", "room_code": code})
                    continue

                if room is None:
                    continue

                if mtype == "set_password":
                    room.password = str(msg.get("password", "")).strip()
                elif mtype == "broadcast_state":
                    raw_state = msg.get("state_json")
                    if isinstance(raw_state, str) and raw_state:
                        room.latest_state_json = raw_state
                        frame = _encode_ws_frame(raw_state.encode("utf-8"), opcode=0x1)
                        for pw in list(room.players.values()):
                            try:
                                pw.write(frame)
                                await asyncio.wait_for(pw.drain(), timeout=1.5)
                            except Exception:
                                pass
                elif mtype == "broadcast_event":
                    ev = msg.get("event")
                    if isinstance(ev, dict):
                        frame = _encode_ws_frame(json.dumps(ev).encode("utf-8"), opcode=0x1)
                        for pw in list(room.players.values()):
                            try:
                                pw.write(frame)
                                await asyncio.wait_for(pw.drain(), timeout=1.5)
                            except Exception:
                                pass
                elif mtype == "send_to_client":
                    cid = str(msg.get("client_id", ""))
                    payload = msg.get("payload")
                    pw = room.players.get(cid)
                    if pw is not None and isinstance(payload, dict):
                        await self._send_json(pw, payload)
                elif mtype == "kick_client":
                    cid = str(msg.get("client_id", ""))
                    reason = str(msg.get("reason", "Removed by GM"))
                    pw = room.players.pop(cid, None)
                    room.player_names.pop(cid, None)
                    if pw is not None:
                        await self._send_json(pw, {"type": "kicked", "reason": reason})
                        try:
                            pw.write(_encode_ws_frame(b"", opcode=0x8))
                            await pw.drain()
                            pw.close()
                        except Exception:
                            pass
        except Exception:
            pass
        finally:
            if room is not None:
                self.rooms.pop(room.code, None)
                for pw in list(room.players.values()):
                    await self._send_json(pw, {"type": "kicked", "reason": "GM ended the online session."})
                    try:
                        pw.close()
                    except Exception:
                        pass
                room.players.clear()
            try:
                writer.close()
            except Exception:
                pass

    async def _handle_player_ws(self, reader: asyncio.StreamReader, writer: asyncio.StreamWriter, room_code: str):
        peer = writer.get_extra_info("peername")
        peer_str = f"{peer[0]}:{peer[1]}" if isinstance(peer, tuple) and len(peer) >= 2 else str(peer or "remote")
        cid = uuid.uuid4().hex[:8]
        joined_room: Optional[RelayRoom] = None
        authed = False

        try:
            while True:
                opcode, data = await _read_ws_frame(reader)
                if opcode is None or opcode == 0x8:
                    break
                if opcode == 0x9:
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
                    code = str(msg.get("room", "") or room_code).strip().upper()
                    room = self.rooms.get(code)
                    if room is None:
                        await self._send_json(writer, {"type": "auth_error", "error": f"Room '{code or '?'}' not found or GM is offline."})
                        continue
                    pw = str(msg.get("password", ""))
                    if not verify_password(room.password, pw):
                        await self._send_json(writer, {"type": "auth_error", "error": "Incorrect session password."})
                        continue
                    pname = str(msg.get("name", "")).strip()[:28] or f"Player {cid[:4]}"
                    joined_room = room
                    authed = True
                    room.players[cid] = writer
                    room.player_names[cid] = pname
                    # Ask DM Host to register session & push permissions/state!
                    await self._send_json(room.host_writer, {
                        "type": "player_joined",
                        "client_id": cid,
                        "name": pname,
                        "remote_addr": peer_str,
                    })
                    if room.latest_state_json and room.latest_state_json != "{}":
                        await self._send_raw_text(writer, room.latest_state_json)
                    continue

                if not authed or joined_room is None:
                    await self._send_json(writer, {"type": "error", "error": "Not authenticated."})
                    continue

                await self._send_json(joined_room.host_writer, {
                    "type": "player_action",
                    "client_id": cid,
                    "action": mtype,
                    "payload": msg,
                })
        except Exception:
            pass
        finally:
            if authed and joined_room is not None:
                joined_room.players.pop(cid, None)
                joined_room.player_names.pop(cid, None)
                await self._send_json(joined_room.host_writer, {
                    "type": "player_left",
                    "client_id": cid,
                })
            try:
                writer.close()
            except Exception:
                pass


def main():
    parser = argparse.ArgumentParser(description="InfinityGrid Tabletop Multi-Client Relay Server")
    parser.add_argument("--host", default="0.0.0.0", help="Bind address (default 0.0.0.0)")
    parser.add_argument("--port", type=int, default=int(os.environ.get("PORT", "9000")), help="TCP port (default $PORT or 9000)")
    args = parser.parse_args()

    srv = RelayServer()

    async def _serve():
        server = await asyncio.start_server(srv._handle_conn, args.host, args.port)
        addrs = ", ".join(str(s.getsockname()) for s in server.sockets)
        print(f"InfinityGrid Relay Server listening on {addrs}")
        async with server:
            await server.serve_forever()

    try:
        asyncio.run(_serve())
    except KeyboardInterrupt:
        print("\nRelay server stopped.")


if __name__ == "__main__":
    main()
