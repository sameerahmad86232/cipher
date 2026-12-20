"""Cross-platform DesktopBackend protocol + Windows execution implementation."""

from __future__ import annotations

import base64
import ctypes
import io
import os
import platform
import subprocess
import time
import urllib.parse
import webbrowser
from abc import ABC, abstractmethod
from typing import Any

from .protocol import (
    ALLOWED_ANCHORS,
    ALLOWED_MEDIA_COMMANDS,
    ALLOWED_MOUSE_BUTTONS,
    validate_key_name,
    validate_safe_url,
)


def annotate_grid_image(png_or_rgb_image: Any, max_width: int = 960, quality: int = 62) -> tuple[str, int, int]:
    """Resize screenshot and optionally overlay a crisp 3x3 numbered grid (1-9)."""
    from PIL import Image, ImageDraw, ImageFont

    img = png_or_rgb_image.convert("RGB")
    orig_w, orig_h = img.size
    if orig_w > max_width:
        scale = max_width / float(orig_w)
        img = img.resize((max_width, max(1, int(orig_h * scale))), Image.Resampling.LANCZOS)

    w, h = img.size
    draw = ImageDraw.Draw(img, "RGBA")
    cell_w = w / 3.0
    cell_h = h / 3.0

    # Grid lines
    for i in (1, 2):
        x = int(cell_w * i)
        y = int(cell_h * i)
        draw.line([(x, 0), (x, h)], fill=(0, 229, 255, 220), width=3)
        draw.line([(0, y), (w, y)], fill=(0, 229, 255, 220), width=3)

    # Number badges 1..9
    try:
        font = ImageFont.load_default(size=max(24, int(min(cell_w, cell_h) * 0.25)))
    except TypeError:
        font = ImageFont.load_default()

    for idx in range(9):
        row, col = divmod(idx, 3)
        cx = int(col * cell_w + cell_w / 2)
        cy = int(row * cell_h + cell_h / 2)
        radius = max(20, int(min(cell_w, cell_h) * 0.16))
        draw.ellipse(
            [(cx - radius, cy - radius), (cx + radius, cy + radius)],
            fill=(15, 23, 42, 185),
            outline=(0, 229, 255, 240),
            width=3,
        )
        label = str(idx + 1)
        bbox = draw.textbbox((0, 0), label, font=font)
        tw = bbox[2] - bbox[0]
        th = bbox[3] - bbox[1]
        draw.text((cx - tw / 2, cy - th / 2 - 2), label, fill=(255, 255, 255, 255), font=font)

    buf = io.BytesIO()
    img.save(buf, format="JPEG", quality=quality)
    return base64.b64encode(buf.getvalue()).decode("ascii"), orig_w, orig_h


def compress_screenshot(image: Any, max_width: int = 960, quality: int = 62) -> tuple[str, int, int]:
    from PIL import Image

    img = image.convert("RGB")
    orig_w, orig_h = img.size
    if orig_w > max_width:
        scale = max_width / float(orig_w)
        img = img.resize((max_width, max(1, int(orig_h * scale))), Image.Resampling.LANCZOS)
    buf = io.BytesIO()
    img.save(buf, format="JPEG", quality=quality)
    return base64.b64encode(buf.getvalue()).decode("ascii"), orig_w, orig_h


def grid_cell_to_xy(cell: int, screen_w: int, screen_h: int) -> tuple[int, int]:
    if cell < 1 or cell > 9:
        raise ValueError("Grid cell must be between 1 and 9")
    row, col = divmod(cell - 1, 3)
    x = int((col + 0.5) * screen_w / 3.0)
    y = int((row + 0.5) * screen_h / 3.0)
    return x, y


class DesktopBackend(ABC):
    @abstractmethod
    def screen_size(self) -> tuple[int, int]: ...

    @abstractmethod
    def move_cursor_rel(self, dx: int, dy: int) -> str: ...

    @abstractmethod
    def move_cursor_abs(self, x: int, y: int) -> str: ...

    @abstractmethod
    def move_cursor_anchor(self, anchor: str) -> str: ...

    @abstractmethod
    def click(self, button: str = "left", clicks: int = 1) -> str: ...

    @abstractmethod
    def mouse_down(self, button: str = "left") -> str: ...

    @abstractmethod
    def mouse_up(self, button: str = "left") -> str: ...

    @abstractmethod
    def scroll(self, direction: str, amount: int = 5) -> str: ...

    @abstractmethod
    def grid_click(self, cell: int, button: str = "left", clicks: int = 1) -> str: ...

    @abstractmethod
    def windows_search(self, query: str, press_enter: bool = True) -> str: ...

    @abstractmethod
    def open_app(self, name: str) -> str: ...

    @abstractmethod
    def open_url(self, url: str) -> str: ...

    @abstractmethod
    def web_search(self, query: str, engine: str = "google") -> str: ...

    @abstractmethod
    def click_ui(self, label: str) -> str: ...

    @abstractmethod
    def type_text(self, text: str, press_enter: bool = False) -> str: ...

    @abstractmethod
    def press_key(self, key: str) -> str: ...

    @abstractmethod
    def hotkey(self, keys: list[str]) -> str: ...

    @abstractmethod
    def volume_change(self, delta: int) -> str: ...

    @abstractmethod
    def volume_set(self, level: int) -> str: ...

    @abstractmethod
    def volume_mute(self, muted: bool | None = None) -> str: ...

    @abstractmethod
    def media_control(self, command: str) -> str: ...

    @abstractmethod
    def brightness_change(self, delta: int) -> str: ...

    @abstractmethod
    def brightness_set(self, level: int) -> str: ...

    @abstractmethod
    def screenshot(self, include_grid: bool = False) -> dict[str, Any]: ...

    @abstractmethod
    def open_drop_folder(self) -> str: ...

    @abstractmethod
    def power_action(self, mode: str) -> str: ...

    @abstractmethod
    def get_context(self) -> dict[str, Any]: ...


class WindowsBackend(DesktopBackend):
    """Real Windows controller using pyautogui, UI Automation, pycaw, and Pillow."""

    def __init__(self) -> None:
        self._is_windows = platform.system().lower() == "windows"

    def _pg(self) -> Any:
        import pyautogui

        pyautogui.FAILSAFE = True
        pyautogui.PAUSE = 0.03
        return pyautogui

    def screen_size(self) -> tuple[int, int]:
        pg = self._pg()
        size = pg.size()
        return int(size.width), int(size.height)

    def _clamp(self, x: int, y: int) -> tuple[int, int]:
        w, h = self.screen_size()
        # Keep 6px margin inside corners so pyautogui failsafe isn't tripped accidentally.
        return max(6, min(w - 7, x)), max(6, min(h - 7, y))

    def move_cursor_rel(self, dx: int, dy: int) -> str:
        dx = max(-1200, min(1200, int(dx)))
        dy = max(-1200, min(1200, int(dy)))
        pg = self._pg()
        cx, cy = pg.position()
        nx, ny = self._clamp(int(cx) + dx, int(cy) + dy)
        pg.moveTo(nx, ny, duration=0.12)
        return f"Moved pointer to ({nx}, {ny})"

    def move_cursor_abs(self, x: int, y: int) -> str:
        nx, ny = self._clamp(int(x), int(y))
        pg = self._pg()
        pg.moveTo(nx, ny, duration=0.12)
        return f"Moved pointer to ({nx}, {ny})"

    def move_cursor_anchor(self, anchor: str) -> str:
        anchor = anchor.lower().strip()
        if anchor not in ALLOWED_ANCHORS:
            raise ValueError(f"Unsupported anchor: {anchor}")
        w, h = self.screen_size()
        targets = {
            "center": (w // 2, h // 2),
            "top_left": (40, 40),
            "top_right": (w - 40, 40),
            "bottom_left": (40, h - 60),
            "bottom_right": (w - 40, h - 60),
            "taskbar": (w // 2, h - 22),
        }
        x, y = targets[anchor]
        return self.move_cursor_abs(x, y)

    def click(self, button: str = "left", clicks: int = 1) -> str:
        button = button.lower().strip()
        if button not in ALLOWED_MOUSE_BUTTONS:
            raise ValueError(f"Unsupported mouse button: {button}")
        clicks = max(1, min(2, int(clicks)))
        pg = self._pg()
        pg.click(button=button, clicks=clicks)
        label = "Double-clicked" if clicks == 2 else f"{button.title()}-clicked"
        return label

    def mouse_down(self, button: str = "left") -> str:
        button = button.lower().strip()
        if button not in ALLOWED_MOUSE_BUTTONS:
            raise ValueError(f"Unsupported mouse button: {button}")
        self._pg().mouseDown(button=button)
        return f"Holding {button} mouse button"

    def mouse_up(self, button: str = "left") -> str:
        button = button.lower().strip()
        if button not in ALLOWED_MOUSE_BUTTONS:
            raise ValueError(f"Unsupported mouse button: {button}")
        self._pg().mouseUp(button=button)
        return f"Released {button} mouse button"

    def scroll(self, direction: str, amount: int = 5) -> str:
        direction = direction.lower().strip()
        amount = max(1, min(20, int(amount)))
        pg = self._pg()
        clicks = amount * 120
        if direction == "up":
            pg.scroll(clicks)
        elif direction == "down":
            pg.scroll(-clicks)
        elif direction == "left":
            pg.hscroll(-clicks)
        elif direction == "right":
            pg.hscroll(clicks)
        else:
            raise ValueError(f"Unsupported scroll direction: {direction}")
        return f"Scrolled {direction} ({amount})"

    def grid_click(self, cell: int, button: str = "left", clicks: int = 1) -> str:
        w, h = self.screen_size()
        x, y = grid_cell_to_xy(int(cell), w, h)
        self.move_cursor_abs(x, y)
        res = self.click(button=button, clicks=clicks)
        return f"{res} grid cell {cell} at ({x}, {y})"

    def windows_search(self, query: str, press_enter: bool = True) -> str:
        query = query.strip()[:200]
        if not query:
            raise ValueError("Search query cannot be empty")
        pg = self._pg()
        pg.press("win")
        time.sleep(0.45)
        self.type_text(query, press_enter=press_enter)
        return f"Searched Windows for '{query}'"

    def open_app(self, name: str) -> str:
        cleaned = name.strip()[:120]
        if not cleaned:
            raise ValueError("App name cannot be empty")
        if self._is_windows and (
            cleaned.startswith("ms-settings:")
            or cleaned.startswith("shell:")
            or cleaned in {
                "chrome",
                "msedge",
                "firefox",
                "notepad",
                "calc",
                "code",
                "explorer",
                "taskmgr",
                "wt",
                "cmd",
                "powershell",
                "mspaint",
                "winword",
                "excel",
                "powerpnt",
            }
        ):
            try:
                os.startfile(cleaned)  # type: ignore[attr-defined]
                return f"Launched {cleaned}"
            except OSError:
                pass
        # Fallback: Windows Search launches Store/Start menu apps cleanly.
        return self.windows_search(cleaned, press_enter=True)

    def open_url(self, url: str) -> str:
        safe = validate_safe_url(url)
        webbrowser.open(safe)
        return f"Opened {safe}"

    def web_search(self, query: str, engine: str = "google") -> str:
        encoded = urllib.parse.quote_plus(query.strip()[:300])
        if engine.lower() == "youtube":
            url = f"https://www.youtube.com/results?search_query={encoded}"
        else:
            url = f"https://www.google.com/search?q={encoded}"
        webbrowser.open(url)
        return f"Searched {engine.title()} for '{query.strip()}'"

    def click_ui(self, label: str) -> str:
        target = label.strip().lower()
        if not target:
            raise ValueError("UI label cannot be empty")
        if not self._is_windows:
            raise RuntimeError("Windows UI Automation is only available on Windows")
        try:
            import uiautomation as auto  # type: ignore[import-not-found]
        except ImportError as exc:
            raise RuntimeError("Install 'uiautomation' on Windows for click-by-label support") from exc

        root = auto.GetForegroundControl()
        if root is None:
            raise RuntimeError("No active window found")

        best = None
        for ctrl, _depth in auto.WalkControl(root, includeTop=False, maxDepth=6):
            name = (ctrl.Name or "").strip()
            if not name:
                continue
            low = name.lower()
            rect = ctrl.BoundingRectangle
            if rect.width() <= 0 or rect.height() <= 0:
                continue
            if low == target:
                best = (ctrl, name, rect)
                break
            if target in low and best is None:
                best = (ctrl, name, rect)

        if best is None:
            raise RuntimeError(f"Could not find UI element matching '{label}' in active window")
        _, matched_name, rect = best
        cx = int((rect.left + rect.right) / 2)
        cy = int((rect.top + rect.bottom) / 2)
        self.move_cursor_abs(cx, cy)
        self.click("left", 1)
        return f"Clicked '{matched_name}' at ({cx}, {cy})"

    def type_text(self, text: str, press_enter: bool = False) -> str:
        if len(text) > 2000:
            raise ValueError("Text too long (max 2000 chars)")
        pg = self._pg()
        is_simple_ascii = all(32 <= ord(ch) < 127 for ch in text)
        if is_simple_ascii:
            pg.write(text, interval=0.015)
        else:
            try:
                import pyperclip  # type: ignore[import-not-found]

                old = pyperclip.paste()
                pyperclip.copy(text)
                pg.hotkey("ctrl", "v")
                time.sleep(0.08)
                pyperclip.copy(old)
            except Exception:
                pg.write(text.encode("ascii", errors="ignore").decode("ascii"), interval=0.015)
        if press_enter:
            pg.press("enter")
        return f"Typed {len(text)} character(s)"

    def press_key(self, key: str) -> str:
        validated = validate_key_name(key)
        self._pg().press(validated)
        return f"Pressed {validated}"

    def hotkey(self, keys: list[str]) -> str:
        if not keys or len(keys) > 4:
            raise ValueError("Hotkey must have 1 to 4 keys")
        validated = [validate_key_name(k) for k in keys]
        pg = self._pg()
        if len(validated) == 1:
            pg.press(validated[0])
        else:
            pg.hotkey(*validated)
        return f"Pressed {'+'.join(validated)}"

    def _get_pycaw_volume(self) -> Any | None:
        if not self._is_windows:
            return None
        try:
            from ctypes import POINTER, cast
            from comtypes import CLSCTX_ALL  # type: ignore[import-not-found]
            from pycaw.pycaw import AudioUtilities, IAudioEndpointVolume  # type: ignore[import-not-found]

            devices = AudioUtilities.GetSpeakers()
            interface = devices.Activate(IAudioEndpointVolume._iid_, CLSCTX_ALL, None)
            return cast(interface, POINTER(IAudioEndpointVolume))
        except Exception:
            return None

    def volume_change(self, delta: int) -> str:
        delta = max(-50, min(50, int(delta)))
        endpoint = self._get_pycaw_volume()
        if endpoint is not None:
            current = int(round(endpoint.GetMasterVolumeLevelScalar() * 100))
            target = max(0, min(100, current + delta))
            endpoint.SetMasterVolumeLevelScalar(target / 100.0, None)
            return f"Volume set to {target}%"
        pg = self._pg()
        key = "volumeup" if delta >= 0 else "volumedown"
        steps = max(1, min(15, abs(delta) // 2 or 1))
        for _ in range(steps):
            pg.press(key)
        return f"Adjusted volume by {delta:+d}%"

    def volume_set(self, level: int) -> str:
        level = max(0, min(100, int(level)))
        endpoint = self._get_pycaw_volume()
        if endpoint is not None:
            endpoint.SetMasterVolumeLevelScalar(level / 100.0, None)
            return f"Volume set to {level}%"
        raise RuntimeError("Exact volume set requires pycaw on Windows (use volume up/down)")

    def volume_mute(self, muted: bool | None = None) -> str:
        endpoint = self._get_pycaw_volume()
        if endpoint is not None:
            if muted is None:
                muted = not bool(endpoint.GetMute())
            endpoint.SetMute(1 if muted else 0, None)
            return "Muted audio" if muted else "Unmuted audio"
        self._pg().press("volumemute")
        return "Toggled mute"

    def media_control(self, command: str) -> str:
        cmd = command.lower().strip()
        if cmd not in ALLOWED_MEDIA_COMMANDS:
            raise ValueError(f"Unsupported media command: {cmd}")
        key_map = {"play_pause": "playpause", "next": "nexttrack", "prev": "prevtrack", "stop": "stop"}
        self._pg().press(key_map[cmd])
        return f"Media: {cmd}"

    def brightness_change(self, delta: int) -> str:
        delta = max(-50, min(50, int(delta)))
        try:
            import screen_brightness_control as sbc  # type: ignore[import-not-found]

            current = sbc.get_brightness(display=0)
            val = current[0] if isinstance(current, list) else int(current)
            target = max(5, min(100, val + delta))
            sbc.set_brightness(target, display=0)
            return f"Brightness set to {target}%"
        except Exception as exc:
            raise RuntimeError(f"Brightness control unavailable: {exc}") from exc

    def brightness_set(self, level: int) -> str:
        level = max(5, min(100, int(level)))
        try:
            import screen_brightness_control as sbc  # type: ignore[import-not-found]

            sbc.set_brightness(level, display=0)
            return f"Brightness set to {level}%"
        except Exception as exc:
            raise RuntimeError(f"Brightness control unavailable: {exc}") from exc

    def screenshot(self, include_grid: bool = False) -> dict[str, Any]:
        from PIL import ImageGrab

        img = ImageGrab.grab()
        if include_grid:
            b64, w, h = annotate_grid_image(img)
        else:
            b64, w, h = compress_screenshot(img)
        return {"image_jpeg_b64": b64, "width": w, "height": h, "grid": include_grid}

    def open_drop_folder(self) -> str:
        from pathlib import Path

        drop_dir = Path.home() / "Downloads" / "VoicePCDrop"
        drop_dir.mkdir(parents=True, exist_ok=True)
        if self._is_windows:
            os.startfile(str(drop_dir))  # type: ignore[attr-defined]
        else:
            subprocess.Popen(["xdg-open", str(drop_dir)])
        return f"Opened {drop_dir}"

    def power_action(self, mode: str) -> str:
        mode = mode.lower().strip()
        if mode == "lock":
            if self._is_windows:
                ctypes.windll.user32.LockWorkStation()  # type: ignore[attr-defined]
                return "Locked workstation"
            raise RuntimeError("Lock is only implemented for Windows")
        if mode == "sleep":
            if self._is_windows:
                subprocess.Popen(["rundll32.exe", "powrprof.dll,SetSuspendState", "0,1,0"])
                return "Putting laptop to sleep"
            raise RuntimeError("Sleep is only implemented for Windows")
        if mode == "restart":
            if self._is_windows:
                subprocess.Popen(["shutdown", "/r", "/t", "3"])
                return "Restarting laptop in 3 seconds"
            raise RuntimeError("Restart is only implemented for Windows")
        if mode == "shutdown":
            if self._is_windows:
                subprocess.Popen(["shutdown", "/s", "/t", "3"])
                return "Shutting down laptop in 3 seconds"
            raise RuntimeError("Shutdown is only implemented for Windows")
        raise ValueError(f"Unsupported power action: {mode}")

    def get_context(self) -> dict[str, Any]:
        ctx: dict[str, Any] = {"active_window": "", "ui_elements": []}
        if not self._is_windows:
            return ctx
        try:
            import uiautomation as auto  # type: ignore[import-not-found]

            root = auto.GetForegroundControl()
            if root is not None:
                ctx["active_window"] = root.Name or ""
                labels: list[str] = []
                seen: set[str] = set()
                for ctrl, _depth in auto.WalkControl(root, includeTop=False, maxDepth=4):
                    name = (ctrl.Name or "").strip()
                    if not name or name in seen or len(name) > 50:
                        continue
                    seen.add(name)
                    labels.append(name)
                    if len(labels) >= 30:
                        break
                ctx["ui_elements"] = labels
        except Exception:
            pass
        return ctx
