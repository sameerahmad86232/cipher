"""Typed action schemas, allowlist validation, and WebSocket message models."""

from __future__ import annotations

from typing import Any, Literal
from pydantic import BaseModel, Field, field_validator

ActionName = Literal[
    "move_cursor_rel",
    "move_cursor_abs",
    "move_cursor_anchor",
    "click",
    "mouse_down",
    "mouse_up",
    "scroll",
    "grid_click",
    "windows_search",
    "open_app",
    "open_url",
    "web_search",
    "click_ui",
    "type_text",
    "press_key",
    "hotkey",
    "volume_change",
    "volume_set",
    "volume_mute",
    "media_control",
    "brightness_change",
    "brightness_set",
    "screenshot",
    "open_drop_folder",
    "power_action",
    "wait",
]

ALLOWED_ACTION_NAMES: frozenset[str] = frozenset(ActionName.__args__)  # type: ignore[attr-defined]

DESTRUCTIVE_POWER_ACTIONS: frozenset[str] = frozenset({"sleep", "restart", "shutdown"})

ALLOWED_ANCHORS: frozenset[str] = frozenset(
    {"center", "top_left", "top_right", "bottom_left", "bottom_right", "taskbar"}
)

ALLOWED_MOUSE_BUTTONS: frozenset[str] = frozenset({"left", "right", "middle"})

ALLOWED_MEDIA_COMMANDS: frozenset[str] = frozenset({"play_pause", "next", "prev", "stop"})

ALLOWED_KEYS: frozenset[str] = frozenset(
    {
        "enter",
        "return",
        "esc",
        "escape",
        "tab",
        "space",
        "backspace",
        "delete",
        "up",
        "down",
        "left",
        "right",
        "home",
        "end",
        "pageup",
        "pagedown",
        "win",
        "ctrl",
        "alt",
        "shift",
        "capslock",
        "printscreen",
        "f1",
        "f2",
        "f3",
        "f4",
        "f5",
        "f6",
        "f7",
        "f8",
        "f9",
        "f10",
        "f11",
        "f12",
        "volumeup",
        "volumedown",
        "volumemute",
        "playpause",
        "nexttrack",
        "prevtrack",
        *[chr(c) for c in range(ord("a"), ord("z") + 1)],
        *[str(d) for d in range(10)],
        "+",
        "-",
        "=",
        ".",
        ",",
        "/",
    }
)


class ActionCommand(BaseModel):
    action: ActionName
    params: dict[str, Any] = Field(default_factory=dict)
    reason: str = ""
    confirmed: bool = False

    @field_validator("params")
    @classmethod
    def _validate_params_size(cls, value: dict[str, Any]) -> dict[str, Any]:
        if len(value) > 12:
            raise ValueError("Too many parameters in action command")
        return value

    def requires_confirmation(self) -> bool:
        if self.confirmed:
            return False
        if self.action == "power_action":
            target = str(self.params.get("mode", "")).lower().strip()
            return target in DESTRUCTIVE_POWER_ACTIONS
        return False

    def confirmation_prompt(self) -> str:
        if self.action == "power_action":
            mode = str(self.params.get("mode", "power")).lower()
            return f"Are you sure you want to {mode} your laptop?"
        return f"Confirm action: {self.action}"


class ActionResult(BaseModel):
    ok: bool
    action: str
    message: str
    data: dict[str, Any] = Field(default_factory=dict)


def validate_safe_url(url: str) -> str:
    """Allow only http/https URLs and bare domain names."""
    import re

    cleaned = url.strip()
    if not cleaned:
        raise ValueError("URL cannot be empty")
    lower = cleaned.lower()
    # Reject explicit schemes such as javascript:, data:, file:, vbscript:, etc.
    scheme_match = re.match(r"^([a-z][a-z0-9+.-]*):", lower)
    if scheme_match and scheme_match.group(1) not in {"http", "https"}:
        raise ValueError("Only http and https URLs are allowed")
    if "://" not in cleaned:
        if ":" in cleaned.split("/", 1)[0]:
            raise ValueError("Only http and https URLs are allowed")
        cleaned = f"https://{cleaned}"
    lower = cleaned.lower()
    if not (lower.startswith("http://") or lower.startswith("https://")):
        raise ValueError("Only http and https URLs are allowed")
    return cleaned


def validate_key_name(key: str) -> str:
    normalized = key.strip().lower().replace(" ", "")
    aliases = {
        "control": "ctrl",
        "windows": "win",
        "super": "win",
        "cmd": "win",
        "return": "enter",
        "escape": "esc",
        "del": "delete",
        "pgup": "pageup",
        "pgdn": "pagedown",
        "plus": "+",
        "minus": "-",
    }
    normalized = aliases.get(normalized, normalized)
    if normalized not in ALLOWED_KEYS:
        raise ValueError(f"Unsupported key: {key!r}")
    return normalized


class ToolCatalog:
    """Concise action schema description injected into free AI system prompts."""

    @staticmethod
    def prompt_schema() -> str:
        return """Available actions (JSON only, no shell commands):
- move_cursor_rel: {"dx": int (-1200..1200), "dy": int (-1200..1200)}
- move_cursor_abs: {"x": int, "y": int}
- move_cursor_anchor: {"anchor": "center"|"top_left"|"top_right"|"bottom_left"|"bottom_right"|"taskbar"}
- click: {"button": "left"|"right"|"middle", "clicks": 1|2}
- mouse_down: {"button": "left"|"right"|"middle"}
- mouse_up: {"button": "left"|"right"|"middle"}
- scroll: {"direction": "up"|"down"|"left"|"right", "amount": int (1..20)}
- grid_click: {"cell": int (1..9), "clicks": 1|2, "button": "left"|"right"}
- windows_search: {"query": str, "press_enter": bool}
- open_app: {"name": str}
- open_url: {"url": str}
- web_search: {"query": str, "engine": "google"|"youtube"}
- click_ui: {"label": str}
- type_text: {"text": str, "press_enter": bool}
- press_key: {"key": str}
- hotkey: {"keys": [str, ...]}
- volume_change: {"delta": int (-50..50)}
- volume_set: {"level": int (0..100)}
- volume_mute: {"muted": bool|null}
- media_control: {"command": "play_pause"|"next"|"prev"|"stop"}
- brightness_change: {"delta": int (-50..50)}
- brightness_set: {"level": int (0..100)}
- screenshot: {"include_grid": bool}
- power_action: {"mode": "lock"|"sleep"|"restart"|"shutdown"}
- wait: {"seconds": float (0.1..3.0)}"""
