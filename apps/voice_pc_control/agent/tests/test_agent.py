"""Comprehensive tests for Voice PC Control Agent (mocked DesktopBackend)."""

from __future__ import annotations

import asyncio
import base64
import sys
import unittest
from pathlib import Path
from typing import Any

from PIL import Image

# Ensure `agent` package is importable regardless of pytest/unittest invocation dir.
ROOT = Path(__file__).resolve().parents[2]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from agent.config import AgentConfig
from agent.executor import ActionExecutor
from agent.intents import parse_voice_command
from agent.main import _PairRateLimiter, create_app
from agent.planner import PlanResponse, extract_json_object, parse_plan_response
from agent.protocol import ActionCommand, validate_key_name, validate_safe_url
from agent.windows_backend import DesktopBackend, annotate_grid_image, grid_cell_to_xy


class FakeBackend(DesktopBackend):
    def __init__(self) -> None:
        self.calls: list[tuple[str, Any]] = []

    def screen_size(self) -> tuple[int, int]:
        return (1920, 1080)

    def move_cursor_rel(self, dx: int, dy: int) -> str:
        self.calls.append(("move_cursor_rel", (dx, dy)))
        return f"Moved ({dx}, {dy})"

    def move_cursor_abs(self, x: int, y: int) -> str:
        self.calls.append(("move_cursor_abs", (x, y)))
        return f"Moved to ({x}, {y})"

    def move_cursor_anchor(self, anchor: str) -> str:
        self.calls.append(("move_cursor_anchor", anchor))
        return f"Anchor {anchor}"

    def click(self, button: str = "left", clicks: int = 1) -> str:
        self.calls.append(("click", (button, clicks)))
        return f"Click {button}x{clicks}"

    def mouse_down(self, button: str = "left") -> str:
        self.calls.append(("mouse_down", button))
        return "down"

    def mouse_up(self, button: str = "left") -> str:
        self.calls.append(("mouse_up", button))
        return "up"

    def scroll(self, direction: str, amount: int = 5) -> str:
        self.calls.append(("scroll", (direction, amount)))
        return f"scroll {direction} {amount}"

    def grid_click(self, cell: int, button: str = "left", clicks: int = 1) -> str:
        self.calls.append(("grid_click", (cell, button, clicks)))
        return f"grid {cell}"

    def windows_search(self, query: str, press_enter: bool = True) -> str:
        self.calls.append(("windows_search", (query, press_enter)))
        return f"searched {query}"

    def open_app(self, name: str) -> str:
        self.calls.append(("open_app", name))
        return f"opened {name}"

    def open_url(self, url: str) -> str:
        self.calls.append(("open_url", url))
        return f"url {url}"

    def web_search(self, query: str, engine: str = "google") -> str:
        self.calls.append(("web_search", (query, engine)))
        return f"web {engine} {query}"

    def click_ui(self, label: str) -> str:
        self.calls.append(("click_ui", label))
        return f"clicked {label}"

    def type_text(self, text: str, press_enter: bool = False) -> str:
        self.calls.append(("type_text", (text, press_enter)))
        return f"typed {text}"

    def press_key(self, key: str) -> str:
        self.calls.append(("press_key", key))
        return f"key {key}"

    def hotkey(self, keys: list[str]) -> str:
        self.calls.append(("hotkey", tuple(keys)))
        return f"hotkey {'+'.join(keys)}"

    def volume_change(self, delta: int) -> str:
        self.calls.append(("volume_change", delta))
        return f"vol {delta}"

    def volume_set(self, level: int) -> str:
        self.calls.append(("volume_set", level))
        return f"vol={level}"

    def volume_mute(self, muted: bool | None = None) -> str:
        self.calls.append(("volume_mute", muted))
        return f"mute={muted}"

    def media_control(self, command: str) -> str:
        self.calls.append(("media_control", command))
        return f"media {command}"

    def brightness_change(self, delta: int) -> str:
        self.calls.append(("brightness_change", delta))
        return f"bright {delta}"

    def brightness_set(self, level: int) -> str:
        self.calls.append(("brightness_set", level))
        return f"bright={level}"

    def screenshot(self, include_grid: bool = False) -> dict[str, Any]:
        self.calls.append(("screenshot", include_grid))
        img = Image.new("RGB", (320, 180), color=(30, 41, 59))
        b64, w, h = annotate_grid_image(img)
        return {"image_jpeg_b64": b64, "width": w, "height": h, "grid": include_grid}

    def open_drop_folder(self) -> str:
        self.calls.append(("open_drop_folder", True))
        return "Opened drop folder"

    def power_action(self, mode: str) -> str:
        self.calls.append(("power_action", mode))
        return f"power {mode}"

    def get_context(self) -> dict[str, Any]:
        return {"active_window": "Chrome", "ui_elements": ["Search", "New Tab", "Back"]}


class FakePlanner:
    def __init__(self, responses: list[PlanResponse]) -> None:
        self._responses = list(responses)
        self.calls = 0

    def plan_step(self, utterance: str, context: dict[str, Any], history: list[str], screenshot_b64: str | None = None) -> PlanResponse:
        resp = self._responses[min(self.calls, len(self._responses) - 1)]
        self.calls += 1
        return resp


class TestIntentsAndProtocol(unittest.TestCase):
    def test_pointer_and_turtle_commands(self) -> None:
        cmds = parse_voice_command("move turtle left 200 pixels")
        self.assertIsNotNone(cmds)
        assert cmds
        self.assertEqual(cmds[0].action, "move_cursor_rel")
        self.assertEqual(cmds[0].params, {"dx": -200, "dy": 0})

        cmds = parse_voice_command("move pointer up a little", step_size=120)
        assert cmds
        self.assertEqual(cmds[0].params, {"dx": 0, "dy": -40})

        cmds = parse_voice_command("move mouse to taskbar")
        assert cmds
        self.assertEqual(cmds[0].action, "move_cursor_anchor")
        self.assertEqual(cmds[0].params["anchor"], "taskbar")

    def test_windows_search_and_apps(self) -> None:
        cmds = parse_voice_command("go to windows search and search for calculator")
        assert cmds
        self.assertEqual(cmds[0].action, "windows_search")
        self.assertEqual(cmds[0].params, {"query": "calculator", "press_enter": True})

        cmds = parse_voice_command("open vs code")
        assert cmds
        self.assertEqual(cmds[0].action, "open_app")
        self.assertEqual(cmds[0].params["name"], "code")

        cmds = parse_voice_command("search youtube for lo-fi beats")
        assert cmds
        self.assertEqual(cmds[0].action, "web_search")
        self.assertEqual(cmds[0].params["engine"], "youtube")

    def test_typing_hotkeys_grid_and_chaining(self) -> None:
        cmds = parse_voice_command("Type Hello World and press enter")
        assert cmds
        self.assertEqual(cmds[0].action, "type_text")
        self.assertEqual(cmds[0].params, {"text": "Hello World", "press_enter": True})

        cmds = parse_voice_command("move right then double click")
        assert cmds
        self.assertEqual([c.action for c in cmds], ["move_cursor_rel", "click"])
        self.assertEqual(cmds[1].params["clicks"], 2)

        cmds = parse_voice_command("five", grid_mode=True)
        assert cmds
        self.assertEqual(cmds[0].action, "grid_click")
        self.assertEqual(cmds[0].params["cell"], 5)

        cmds = parse_voice_command("click Save button")
        assert cmds
        self.assertEqual(cmds[0].action, "click_ui")
        self.assertEqual(cmds[0].params["label"], "save")

    def test_volume_media_brightness_power(self) -> None:
        cmds = parse_voice_command("set volume to 45%")
        assert cmds
        self.assertEqual(cmds[0].action, "volume_set")
        self.assertEqual(cmds[0].params["level"], 45)

        cmds = parse_voice_command("brightness down")
        assert cmds
        self.assertEqual(cmds[0].action, "brightness_change")

        cmds = parse_voice_command("pause video")
        assert cmds
        self.assertEqual(cmds[0].action, "media_control")

        cmds = parse_voice_command("shut down laptop")
        assert cmds
        self.assertEqual(cmds[0].action, "power_action")
        self.assertTrue(cmds[0].requires_confirmation())

        cmds = parse_voice_command("lock laptop")
        assert cmds
        self.assertFalse(cmds[0].requires_confirmation())

    def test_complex_command_defers_to_ai(self) -> None:
        cmds = parse_voice_command("summarize my open project roadmap and prepare a quick note for my team")
        self.assertIsNone(cmds)

    def test_security_validators(self) -> None:
        self.assertEqual(validate_safe_url("example.com"), "https://example.com")
        with self.assertRaises(ValueError):
            validate_safe_url("file:///etc/passwd")
        with self.assertRaises(ValueError):
            validate_safe_url("javascript:alert(1)")
        self.assertEqual(validate_key_name("Windows"), "win")
        with self.assertRaises(ValueError):
            validate_key_name("rm -rf")

    def test_grid_math_and_overlay(self) -> None:
        self.assertEqual(grid_cell_to_xy(1, 900, 600), (150, 100))
        self.assertEqual(grid_cell_to_xy(5, 900, 600), (450, 300))
        self.assertEqual(grid_cell_to_xy(9, 900, 600), (750, 500))
        img = Image.new("RGB", (640, 360), color=(20, 20, 30))
        b64, w, h = annotate_grid_image(img)
        raw = base64.b64decode(b64)
        self.assertTrue(raw.startswith(b"\xff\xd8"))  # JPEG header
        self.assertEqual((w, h), (640, 360))

    def test_ai_json_parser(self) -> None:
        fenced = 'Sure! ```json\n{"done": true, "reply": "Opened settings", "actions": [{"action": "open_app", "params": {"name": "ms-settings:"}}]}\n```'
        data = extract_json_object(fenced)
        self.assertTrue(data["done"])
        plan = parse_plan_response("gemini", fenced)
        self.assertEqual(plan.provider, "gemini")
        self.assertEqual(plan.actions[0].action, "open_app")

    def test_pair_rate_limiter(self) -> None:
        rl = _PairRateLimiter(max_attempts=2, window_sec=60.0)
        self.assertFalse(rl.is_blocked("1.2.3.4"))
        rl.record_failure("1.2.3.4")
        self.assertFalse(rl.is_blocked("1.2.3.4"))
        rl.record_failure("1.2.3.4")
        self.assertTrue(rl.is_blocked("1.2.3.4"))
        rl.reset("1.2.3.4")
        self.assertFalse(rl.is_blocked("1.2.3.4"))


class TestExecutorAndServer(unittest.TestCase):
    def _make_cfg(self) -> AgentConfig:
        return AgentConfig(
            device_name="Test-PC",
            token="secret-token-123",
            pin="123456",
            ai_mode="auto",
            config_path=Path("/tmp/voice_pc_test_config.json"),
        )

    def test_confirmation_gate_for_shutdown(self) -> None:
        backend = FakeBackend()
        executor = ActionExecutor(self._make_cfg(), backend)
        events: list[dict[str, Any]] = []

        async def emit(ev: dict[str, Any]) -> None:
            events.append(ev)

        asyncio.run(executor.handle_voice("shutdown laptop", emit))
        self.assertEqual(backend.calls, [])
        self.assertEqual(events[-1]["type"], "needs_confirmation")
        confirm_id = events[-1]["confirm_id"]

        asyncio.run(executor.confirm(confirm_id, True, emit))
        self.assertEqual(backend.calls, [("power_action", "shutdown")])

    def test_free_ai_fallback_multi_step(self) -> None:
        backend = FakeBackend()
        planner = FakePlanner(
            [
                PlanResponse(
                    provider="ollama",
                    done=False,
                    reply="Opening notepad",
                    actions=[ActionCommand(action="open_app", params={"name": "notepad"})],
                ),
                PlanResponse(
                    provider="ollama",
                    done=True,
                    reply="Typed note",
                    actions=[ActionCommand(action="type_text", params={"text": "Buy milk", "press_enter": False})],
                ),
            ]
        )
        executor = ActionExecutor(self._make_cfg(), backend, planner=planner)  # type: ignore[arg-type]
        events: list[dict[str, Any]] = []

        async def emit(ev: dict[str, Any]) -> None:
            events.append(ev)

        asyncio.run(executor.handle_voice("prepare a quick grocery note in my text editor saying buy milk", emit))
        self.assertEqual(planner.calls, 2)
        self.assertEqual(backend.calls[0], ("open_app", "notepad"))
        self.assertEqual(backend.calls[1], ("type_text", ("Buy milk", False)))
        self.assertEqual(events[-1]["type"], "done")

    def test_app_routes_register_cleanly(self) -> None:
        from agent.main import sanitize_upload_filename

        app = create_app(config=self._make_cfg(), backend=FakeBackend(), enable_discovery=False)
        paths = {route.path for route in app.routes}
        self.assertIn("/health", paths)
        self.assertIn("/pair", paths)
        self.assertIn("/upload", paths)
        self.assertIn("/drops", paths)
        self.assertIn("/ollama/models", paths)
        self.assertIn("/ws", paths)
        self.assertEqual(sanitize_upload_filename("../../etc/passwd"), "passwd")
        self.assertEqual(sanitize_upload_filename('my:bad*file?.pdf'), "my_bad_file_.pdf")


if __name__ == "__main__":
    unittest.main()
