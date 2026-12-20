"""Tier 1: Fast, 100% offline deterministic + fuzzy English voice command parser."""

from __future__ import annotations

import re
from .protocol import ActionCommand

_NUMBER_WORDS = {
    "one": 1,
    "two": 2,
    "three": 3,
    "four": 4,
    "five": 5,
    "six": 6,
    "seven": 7,
    "eight": 8,
    "nine": 9,
    "ten": 10,
}

_APP_ALIASES = {
    "chrome": "chrome",
    "google chrome": "chrome",
    "browser": "chrome",
    "edge": "msedge",
    "microsoft edge": "msedge",
    "firefox": "firefox",
    "notepad": "notepad",
    "note pad": "notepad",
    "calculator": "calc",
    "calc": "calc",
    "vs code": "code",
    "vscode": "code",
    "visual studio code": "code",
    "file explorer": "explorer",
    "explorer": "explorer",
    "files": "explorer",
    "my computer": "explorer",
    "this pc": "explorer",
    "settings": "ms-settings:",
    "windows settings": "ms-settings:",
    "task manager": "taskmgr",
    "terminal": "wt",
    "command prompt": "cmd",
    "cmd": "cmd",
    "powershell": "powershell",
    "paint": "mspaint",
    "spotify": "spotify",
    "word": "winword",
    "excel": "excel",
    "powerpoint": "powerpnt",
    "discord": "discord",
    "whatsapp": "whatsapp",
    "vlc": "vlc",
    "telegram": "telegram",
    "downloads": "shell:Downloads",
    "documents": "shell:Personal",
    "desktop": "shell:Desktop",
}

_SITE_ALIASES = {
    "youtube": "https://www.youtube.com",
    "google": "https://www.google.com",
    "gmail": "https://mail.google.com",
    "github": "https://github.com",
    "chatgpt": "https://chatgpt.com",
    "whatsapp web": "https://web.whatsapp.com",
    "maps": "https://maps.google.com",
    "google maps": "https://maps.google.com",
    "reddit": "https://www.reddit.com",
}

_HOTKEY_PHRASES: list[tuple[str, list[str]]] = [
    ("close window", ["alt", "f4"]),
    ("close this window", ["alt", "f4"]),
    ("close app", ["alt", "f4"]),
    ("switch window", ["alt", "tab"]),
    ("switch app", ["alt", "tab"]),
    ("next window", ["alt", "tab"]),
    ("show desktop", ["win", "d"]),
    ("go to desktop", ["win", "d"]),
    ("minimize all", ["win", "m"]),
    ("minimize window", ["win", "down"]),
    ("minimize", ["win", "down"]),
    ("maximize window", ["win", "up"]),
    ("maximize", ["win", "up"]),
    ("open start menu", ["win"]),
    ("start menu", ["win"]),
    ("open start", ["win"]),
    ("open run", ["win", "r"]),
    ("open file explorer", ["win", "e"]),
    ("open search", ["win", "s"]),
    ("open windows search", ["win", "s"]),
    ("windows search", ["win", "s"]),
    ("go to windows search", ["win", "s"]),
    ("go to search", ["win", "s"]),
    ("task view", ["win", "tab"]),
    ("new tab", ["ctrl", "t"]),
    ("close tab", ["ctrl", "w"]),
    ("reopen tab", ["ctrl", "shift", "t"]),
    ("next tab", ["ctrl", "tab"]),
    ("previous tab", ["ctrl", "shift", "tab"]),
    ("address bar", ["ctrl", "l"]),
    ("go to address bar", ["ctrl", "l"]),
    ("refresh page", ["ctrl", "r"]),
    ("reload page", ["ctrl", "r"]),
    ("refresh", ["f5"]),
    ("reload", ["f5"]),
    ("copy", ["ctrl", "c"]),
    ("paste", ["ctrl", "v"]),
    ("cut", ["ctrl", "x"]),
    ("undo", ["ctrl", "z"]),
    ("redo", ["ctrl", "y"]),
    ("select all", ["ctrl", "a"]),
    ("save file", ["ctrl", "s"]),
    ("save", ["ctrl", "s"]),
    ("find on page", ["ctrl", "f"]),
    ("new window", ["ctrl", "n"]),
    ("zoom in", ["ctrl", "+"]),
    ("zoom out", ["ctrl", "-"]),
    ("reset zoom", ["ctrl", "0"]),
    ("full screen", ["f11"]),
    ("fullscreen", ["f11"]),
    ("go back", ["alt", "left"]),
    ("go forward", ["alt", "right"]),
    ("open task manager", ["ctrl", "shift", "esc"]),
]

_SIMPLE_KEYS = {
    "enter": "enter",
    "return": "enter",
    "escape": "esc",
    "esc": "esc",
    "tab": "tab",
    "space": "space",
    "spacebar": "space",
    "backspace": "backspace",
    "delete": "delete",
    "up": "up",
    "down": "down",
    "left": "left",
    "right": "right",
    "up arrow": "up",
    "down arrow": "down",
    "left arrow": "left",
    "right arrow": "right",
    "home": "home",
    "end": "end",
    "page up": "pageup",
    "page down": "pagedown",
    "windows key": "win",
}


def _clean(text: str) -> str:
    lowered = text.strip().lower()
    lowered = re.sub(r"^(?:hey\s+|ok\s+|okay\s+)?(?:pc|laptop|computer|assistant|please)\s+", "", lowered)
    lowered = re.sub(r"\s+", " ", lowered)
    return lowered.rstrip(".,!?")


def _extract_number(raw: str) -> int | None:
    raw = raw.strip().lower().replace("%", "")
    if raw.isdigit():
        return int(raw)
    return _NUMBER_WORDS.get(raw)


def _split_clauses(text: str) -> list[str]:
    """Split obvious chained instructions without breaking phrases like 'search for cats and dogs'."""
    lowered = text.strip()
    if re.search(r"^(?:type|write|dictate)\b", lowered, re.IGNORECASE):
        return [lowered]
    if re.search(r"(?:windows search|search windows|search start|search google|search youtube|google)\b", lowered, re.IGNORECASE):
        # Preserve single search command like "go to windows search and search for notepad"
        if " and then " not in lowered.lower() and " then " not in lowered.lower():
            return [lowered]
    parts = re.split(r"\s+(?:and then|then)\s+", lowered, flags=re.IGNORECASE)
    return [p.strip() for p in parts if p.strip()]


def _parse_single_clause(raw: str, grid_mode: bool = False, step_size: int = 120) -> list[ActionCommand] | None:
    text = _clean(raw)
    if not text:
        return None

    # --- Typing / dictation ---
    m = re.match(r"^(?:type|write|dictate)(?:\s+text)?\s+(.+)$", raw.strip(), re.IGNORECASE)
    if m:
        payload = m.group(1).strip()
        press_enter = False
        if re.search(r"\s+and\s+press\s+enter$", payload, re.IGNORECASE):
            payload = re.sub(r"\s+and\s+press\s+enter$", "", payload, flags=re.IGNORECASE).strip()
            press_enter = True
        return [ActionCommand(action="type_text", params={"text": payload, "press_enter": press_enter}, reason="Type text")]

    # --- Windows Search ---
    ws_patterns = [
        r"^(?:go\s+to\s+)?(?:windows|start(?:\s+menu)?)\s+search(?:\s+bar)?\s+(?:and\s+)?(?:search|look|find|type)(?:\s+for)?\s+(.+)$",
        r"^search\s+(?:in\s+)?(?:windows|start(?:\s+menu)?)\s+(?:for\s+)?(.+)$",
        r"^windows\s+search\s+(?:for\s+)?(.+)$",
    ]
    for pat in ws_patterns:
        m = re.match(pat, text)
        if m:
            query = m.group(1).strip()
            press_enter = True
            if re.search(r"\bwithout\s+enter\b|\bdon'?t\s+press\s+enter\b", query):
                query = re.sub(r"\s*(?:without\s+enter|don'?t\s+press\s+enter)\s*", "", query).strip()
                press_enter = False
            return [ActionCommand(action="windows_search", params={"query": query, "press_enter": press_enter}, reason=f"Windows Search: {query}")]

    # --- Web search (Google / YouTube) ---
    m = re.match(r"^(?:search\s+youtube\s+for|youtube\s+search)\s+(.+)$", text)
    if m:
        return [ActionCommand(action="web_search", params={"query": m.group(1).strip(), "engine": "youtube"}, reason="YouTube search")]
    m = re.match(r"^(?:search\s+(?:google|the\s+web|online)\s+for|google\s+search|google)\s+(.+)$", text)
    if m:
        return [ActionCommand(action="web_search", params={"query": m.group(1).strip(), "engine": "google"}, reason="Google search")]

    # --- Screenshot / Grid ---
    if re.match(r"^(?:show|open|take|capture|send)\s+(?:the\s+|a\s+)?(?:screen\s*)?grid$|^grid(?:\s+mode)?$", text):
        return [ActionCommand(action="screenshot", params={"include_grid": True}, reason="Show 3x3 click grid")]
    if re.match(r"^(?:take|capture|show|send)\s+(?:a\s+|the\s+)?(?:screen\s*shot|screen)$|^screenshot$", text):
        return [ActionCommand(action="screenshot", params={"include_grid": False}, reason="Capture screenshot")]

    # --- Grid tile click ---
    m = re.match(r"^(double\s+click|right\s+click|click|tap|select|hit)?\s*(?:grid|tile|box|number|cell)\s+([a-z0-9]+)$", text)
    if m:
        verb = (m.group(1) or "click").strip()
        cell = _extract_number(m.group(2))
        if cell is not None and 1 <= cell <= 9:
            return [
                ActionCommand(
                    action="grid_click",
                    params={
                        "cell": cell,
                        "clicks": 2 if "double" in verb else 1,
                        "button": "right" if "right" in verb else "left",
                    },
                    reason=f"Click grid cell {cell}",
                )
            ]
    m = re.match(r"^(double\s+click|right\s+click|click)\s+([1-9]|one|two|three|four|five|six|seven|eight|nine)$", text)
    if m:
        verb = m.group(1)
        cell = _extract_number(m.group(2))
        if cell is not None and 1 <= cell <= 9:
            return [
                ActionCommand(
                    action="grid_click",
                    params={
                        "cell": cell,
                        "clicks": 2 if "double" in verb else 1,
                        "button": "right" if "right" in verb else "left",
                    },
                    reason=f"Click grid cell {cell}",
                )
            ]
    if grid_mode:
        cell = _extract_number(text)
        if cell is not None and 1 <= cell <= 9:
            return [ActionCommand(action="grid_click", params={"cell": cell, "clicks": 1, "button": "left"}, reason=f"Click grid cell {cell}")]

    # --- Mouse anchors ---
    anchor_map = {
        "center": "center",
        "middle": "center",
        "centre": "center",
        "top left": "top_left",
        "top right": "top_right",
        "bottom left": "bottom_left",
        "bottom right": "bottom_right",
        "taskbar": "taskbar",
        "task bar": "taskbar",
    }
    for phrase, anchor in anchor_map.items():
        if re.match(rf"^(?:move|go|jump|put|point)(?:\s+(?:the\s+)?(?:mouse|pointer|cursor|turtle))?\s+(?:to\s+)?(?:the\s+)?{phrase}$", text):
            return [ActionCommand(action="move_cursor_anchor", params={"anchor": anchor}, reason=f"Move pointer to {phrase}")]

    # --- Relative pointer / turtle pointer moves ---
    dir_vectors = {
        "left": (-1, 0),
        "right": (1, 0),
        "up": (0, -1),
        "down": (0, 1),
        "up left": (-1, -1),
        "up right": (1, -1),
        "down left": (-1, 1),
        "down right": (1, 1),
    }
    m = re.match(
        r"^(?:move|go|nudge|slide|shift)(?:\s+(?:the\s+)?(?:mouse|pointer|cursor|turtle))?\s+(up\s+left|up\s+right|down\s+left|down\s+right|left|right|up|down)(?:\s+(?:by\s+)?(\d+)\s*(?:px|pixels)?)?(?:\s+(a\s+little|slightly|bit|small|far|fast|a\s+lot|more))?$",
        text,
    )
    if m:
        direction = re.sub(r"\s+", " ", m.group(1))
        vx, vy = dir_vectors[direction]
        if m.group(2):
            dist = max(5, min(1200, int(m.group(2))))
        else:
            mod = (m.group(3) or "").strip()
            if any(w in mod for w in ("little", "slightly", "bit", "small")):
                dist = max(20, step_size // 3)
            elif any(w in mod for w in ("far", "fast", "lot")):
                dist = min(600, step_size * 2)
            else:
                dist = step_size
        return [ActionCommand(action="move_cursor_rel", params={"dx": vx * dist, "dy": vy * dist}, reason=f"Move pointer {direction} {dist}px")]

    # --- Mouse clicks & holds ---
    if re.match(r"^(?:double\s*click|click\s+twice)$", text):
        return [ActionCommand(action="click", params={"button": "left", "clicks": 2}, reason="Double click")]
    if re.match(r"^(?:right\s*click|context\s+click)$", text):
        return [ActionCommand(action="click", params={"button": "right", "clicks": 1}, reason="Right click")]
    if re.match(r"^(?:middle\s*click)$", text):
        return [ActionCommand(action="click", params={"button": "middle", "clicks": 1}, reason="Middle click")]
    if re.match(r"^(?:left\s*click|click(?:\s+here)?|tap(?:\s+here)?)$", text):
        return [ActionCommand(action="click", params={"button": "left", "clicks": 1}, reason="Left click")]
    if re.match(r"^(?:hold|press\s+and\s+hold|drag\s+start|mouse\s+down)(?:\s+mouse|\s+click)?$", text):
        return [ActionCommand(action="mouse_down", params={"button": "left"}, reason="Hold mouse button")]
    if re.match(r"^(?:release|drop|let\s+go|mouse\s+up)(?:\s+mouse|\s+click)?$", text):
        return [ActionCommand(action="mouse_up", params={"button": "left"}, reason="Release mouse button")]

    # --- Scroll ---
    m = re.match(r"^scroll\s+(up|down|left|right)(?:\s+(a\s+little|a\s+lot|far|fast|\d+))?$", text)
    if m:
        direction = m.group(1)
        mod = (m.group(2) or "").strip()
        if mod.isdigit():
            amount = max(1, min(20, int(mod)))
        elif "little" in mod:
            amount = 2
        elif mod in ("a lot", "far", "fast"):
            amount = 10
        else:
            amount = 5
        return [ActionCommand(action="scroll", params={"direction": direction, "amount": amount}, reason=f"Scroll {direction}")]

    # --- Volume & Media ---
    m = re.match(r"^(?:set\s+)?volume(?:\s+to)?\s+(\d+)\s*%?(?:\s+percent)?$", text)
    if m:
        level = max(0, min(100, int(m.group(1))))
        return [ActionCommand(action="volume_set", params={"level": level}, reason=f"Set volume to {level}%")]
    if re.match(r"^(?:volume\s+up|turn\s+(?:up|it\s+up)(?:\s+the)?\s*(?:volume)?|increase\s+volume|louder)$", text):
        return [ActionCommand(action="volume_change", params={"delta": 10}, reason="Volume up")]
    if re.match(r"^(?:volume\s+down|turn\s+(?:down|it\s+down)(?:\s+the)?\s*(?:volume)?|decrease\s+volume|quieter|lower\s+volume)$", text):
        return [ActionCommand(action="volume_change", params={"delta": -10}, reason="Volume down")]
    if re.match(r"^(?:mute(?:\s+volume|\s+sound|\s+audio)?|silence)$", text):
        return [ActionCommand(action="volume_mute", params={"muted": True}, reason="Mute audio")]
    if re.match(r"^(?:unmute(?:\s+volume|\s+sound|\s+audio)?|sound\s+on)$", text):
        return [ActionCommand(action="volume_mute", params={"muted": False}, reason="Unmute audio")]
    if re.match(r"^(?:toggle\s+mute)$", text):
        return [ActionCommand(action="volume_mute", params={"muted": None}, reason="Toggle mute")]

    if re.match(r"^(?:play|pause|resume|play\s+pause|stop\s+music\s+wait|pause\s+music|play\s+music|pause\s+video|play\s+video|resume\s+video)$", text):
        return [ActionCommand(action="media_control", params={"command": "play_pause"}, reason="Play/Pause media")]
    if re.match(r"^(?:next(?:\s+track|\s+song|\s+video)?|skip(?:\s+song|\s+track)?)$", text):
        return [ActionCommand(action="media_control", params={"command": "next"}, reason="Next track")]
    if re.match(r"^(?:previous|prev|last)(?:\s+track|\s+song|\s+video)?$", text):
        return [ActionCommand(action="media_control", params={"command": "prev"}, reason="Previous track")]

    # --- Brightness ---
    m = re.match(r"^(?:set\s+)?brightness(?:\s+to)?\s+(\d+)\s*%?(?:\s+percent)?$", text)
    if m:
        level = max(0, min(100, int(m.group(1))))
        return [ActionCommand(action="brightness_set", params={"level": level}, reason=f"Set brightness to {level}%")]
    if re.match(r"^(?:brightness\s+up|increase\s+brightness|brighter|screen\s+brighter)$", text):
        return [ActionCommand(action="brightness_change", params={"delta": 10}, reason="Brightness up")]
    if re.match(r"^(?:brightness\s+down|decrease\s+brightness|dimmer|dim\s+screen|lower\s+brightness)$", text):
        return [ActionCommand(action="brightness_change", params={"delta": -10}, reason="Brightness down")]

    # --- Power ---
    if re.match(r"^lock(?:\s+(?:my\s+|the\s+)?(?:laptop|pc|computer|screen|windows))?$", text):
        return [ActionCommand(action="power_action", params={"mode": "lock"}, reason="Lock laptop")]
    if re.match(r"^(?:sleep|put\s+(?:laptop|pc|computer)\s+to\s+sleep|go\s+to\s+sleep)$", text):
        return [ActionCommand(action="power_action", params={"mode": "sleep"}, reason="Sleep laptop")]
    if re.match(r"^(?:restart|reboot)(?:\s+(?:my\s+|the\s+)?(?:laptop|pc|computer))?$", text):
        return [ActionCommand(action="power_action", params={"mode": "restart"}, reason="Restart laptop")]
    if re.match(r"^(?:shut\s*down|power\s+off|turn\s+off)(?:\s+(?:my\s+|the\s+)?(?:laptop|pc|computer))?$", text):
        return [ActionCommand(action="power_action", params={"mode": "shutdown"}, reason="Shut down laptop")]

    # --- Explicit hotkey phrases ---
    for phrase, keys in _HOTKEY_PHRASES:
        if text == phrase:
            return [ActionCommand(action="hotkey", params={"keys": keys}, reason=phrase.title())]

    # --- Press single key ---
    m = re.match(r"^(?:press|hit|tap)\s+(.+)$", text)
    if m:
        candidate = m.group(1).strip()
        if candidate in _SIMPLE_KEYS:
            return [ActionCommand(action="press_key", params={"key": _SIMPLE_KEYS[candidate]}, reason=f"Press {candidate}")]
    if text in _SIMPLE_KEYS:
        return [ActionCommand(action="press_key", params={"key": _SIMPLE_KEYS[text]}, reason=f"Press {text}")]

    # --- Open app / site / URL ---
    m = re.match(r"^(?:open|launch|start|go\s+to)\s+(.+)$", text)
    if m:
        target = m.group(1).strip()
        if target in _SITE_ALIASES:
            return [ActionCommand(action="open_url", params={"url": _SITE_ALIASES[target]}, reason=f"Open {target}")]
        if target in _APP_ALIASES:
            return [ActionCommand(action="open_app", params={"name": _APP_ALIASES[target]}, reason=f"Open {target}")]
        if re.match(r"^(?:https?://)?[a-z0-9-]+(?:\.[a-z0-9-]+)+(?:/.*)?$", target):
            return [ActionCommand(action="open_url", params={"url": target}, reason=f"Open {target}")]
        # Unknown app name: open via Windows Search / app launcher cleanly if short.
        if len(target.split()) <= 3:
            return [ActionCommand(action="open_app", params={"name": target}, reason=f"Open {target}")]

    # --- Click UI element by label ---
    m = re.match(r"^click\s+(?:on\s+)?(?:the\s+)?(.+?)(?:\s+button|\s+link|\s+tab|\s+menu|\s+icon)?$", text)
    if m:
        label = m.group(1).strip()
        if label and label not in {"here", "it", "there", "mouse"}:
            return [ActionCommand(action="click_ui", params={"label": label}, reason=f"Click UI element '{label}'")]

    return None


def parse_voice_command(text: str, grid_mode: bool = False, step_size: int = 120) -> list[ActionCommand] | None:
    """Parse an English voice utterance into one or more ActionCommands.

    Returns None when the command is too complex/ambiguous for offline rules,
    signaling the executor to invoke Tier 2/3 free AI if available.
    """
    clauses = _split_clauses(text)
    if not clauses:
        return None
    actions: list[ActionCommand] = []
    for clause in clauses:
        parsed = _parse_single_clause(clause, grid_mode=grid_mode, step_size=step_size)
        if not parsed:
            return None
        actions.extend(parsed)
    return actions or None
