"""Pure-Python protocol definitions, password helpers, and per-client permission checks for multiclient.

Zero Qt dependencies so networking and authorization can be tested standalone.
"""
import hmac
import secrets
import socket
from dataclasses import dataclass, field
from typing import Dict, List, Optional


DEFAULT_PORT = 8765


def generate_password(length: int = 6) -> str:
    """Generate a readable, unambiguous tabletop session join code (e.g. 'K7M4P9')."""
    alphabet = "ABCDEFGHJKLMNPQRSTUVWXYZ23456789"
    return "".join(secrets.choice(alphabet) for _ in range(max(4, length)))


def verify_password(expected: str, provided: str) -> bool:
    if not expected:
        return True
    return hmac.compare_digest(str(expected).strip(), str(provided or "").strip())


def detect_lan_ip() -> str:
    """Best-effort LAN IP detection for sharing a join link with players on local Wi-Fi."""
    try:
        s = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
        try:
            s.connect(("8.8.8.8", 80))
            ip = s.getsockname()[0]
            if ip and not ip.startswith("127."):
                return ip
        finally:
            s.close()
    except OSError:
        pass
    try:
        ip = socket.gethostbyname(socket.gethostname())
        if ip and not ip.startswith("127."):
            return ip
    except OSError:
        pass
    return "127.0.0.1"


@dataclass
class ClientSession:
    client_id: str
    name: str
    remote_addr: str
    authenticated: bool = False
    owned_tokens: List[str] = field(default_factory=list)  # token IDs assigned to this player
    can_move_token: bool = False
    can_toggle_doors: bool = False
    can_draw_chalk: bool = False
    can_roll_dice: bool = True
    can_ping: bool = True

    def to_public_dict(self) -> Dict:
        return {
            "client_id": self.client_id,
            "name": self.name,
            "remote_addr": self.remote_addr,
            "owned_tokens": list(self.owned_tokens),
            "can_move_token": self.can_move_token,
            "can_toggle_doors": self.can_toggle_doors,
            "can_draw_chalk": self.can_draw_chalk,
            "can_roll_dice": self.can_roll_dice,
            "can_ping": self.can_ping,
        }


def check_action_allowed(session: ClientSession, action: str, payload: dict) -> Optional[str]:
    """Return None if `session` is permitted to perform `action`, or an error string if denied."""
    if not session or not session.authenticated:
        return "Not authenticated."
    if action == "ping":
        return None if session.can_ping else "Pinging is disabled for your session."
    if action in ("roll_dice", "roll_contagion_damage"):
        return None if session.can_roll_dice else "Dice rolling is disabled for your session."
    if action == "toggle_door":
        return None if session.can_toggle_doors else "Door interaction is disabled by the GM."
    if action == "chalk":
        return None if session.can_draw_chalk else "Whiteboard drawing is disabled by the GM."
    if action == "move_token":
        if not session.can_move_token:
            return "Token movement is disabled by the GM."
        tok_id = str(payload.get("token_id", ""))
        if session.owned_tokens and tok_id not in session.owned_tokens:
            return "You can only move tokens assigned to you by the GM."
        return None
    if action in ("request_state", "jump_to_gm", "get_creator_options", "create_character"):
        return None
    return f"Unknown action: {action}"
