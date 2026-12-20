"""Action executor with confirmation gate, multi-step AI loop, and STOP cancellation."""

from __future__ import annotations

import asyncio
import secrets
import time
from typing import Any, Awaitable, Callable

from .config import AgentConfig
from .intents import parse_voice_command
from .planner import FreeAiPlanner
from .protocol import ActionCommand, ActionResult
from .windows_backend import DesktopBackend

EventEmitter = Callable[[dict[str, Any]], Awaitable[None]]


class ActionExecutor:
    def __init__(
        self,
        config: AgentConfig,
        backend: DesktopBackend,
        planner: FreeAiPlanner | None = None,
    ) -> None:
        self.config = config
        self.backend = backend
        self.planner = planner or FreeAiPlanner(config)
        self.grid_mode = False
        self._cancel_event = asyncio.Event()
        self._pending_confirmations: dict[str, ActionCommand] = {}

    def cancel(self) -> None:
        """Immediately halt any running multi-step voice task."""
        self._cancel_event.set()

    def clear_cancel(self) -> None:
        self._cancel_event.clear()

    def execute_single(self, cmd: ActionCommand) -> ActionResult:
        p = cmd.params
        b = self.backend
        try:
            if cmd.action == "move_cursor_rel":
                msg = b.move_cursor_rel(int(p.get("dx", 0)), int(p.get("dy", 0)))
            elif cmd.action == "move_cursor_abs":
                msg = b.move_cursor_abs(int(p.get("x", 0)), int(p.get("y", 0)))
            elif cmd.action == "move_cursor_anchor":
                msg = b.move_cursor_anchor(str(p.get("anchor", "center")))
            elif cmd.action == "click":
                msg = b.click(str(p.get("button", "left")), int(p.get("clicks", 1)))
            elif cmd.action == "mouse_down":
                msg = b.mouse_down(str(p.get("button", "left")))
            elif cmd.action == "mouse_up":
                msg = b.mouse_up(str(p.get("button", "left")))
            elif cmd.action == "scroll":
                msg = b.scroll(str(p.get("direction", "down")), int(p.get("amount", 5)))
            elif cmd.action == "grid_click":
                msg = b.grid_click(int(p["cell"]), str(p.get("button", "left")), int(p.get("clicks", 1)))
            elif cmd.action == "windows_search":
                msg = b.windows_search(str(p.get("query", "")), bool(p.get("press_enter", True)))
            elif cmd.action == "open_app":
                msg = b.open_app(str(p.get("name", "")))
            elif cmd.action == "open_url":
                msg = b.open_url(str(p.get("url", "")))
            elif cmd.action == "web_search":
                msg = b.web_search(str(p.get("query", "")), str(p.get("engine", "google")))
            elif cmd.action == "click_ui":
                msg = b.click_ui(str(p.get("label", "")))
            elif cmd.action == "type_text":
                msg = b.type_text(str(p.get("text", "")), bool(p.get("press_enter", False)))
            elif cmd.action == "press_key":
                msg = b.press_key(str(p.get("key", "")))
            elif cmd.action == "hotkey":
                keys = p.get("keys", [])
                if not isinstance(keys, list):
                    raise ValueError("hotkey 'keys' must be a list")
                msg = b.hotkey([str(k) for k in keys])
            elif cmd.action == "volume_change":
                msg = b.volume_change(int(p.get("delta", 0)))
            elif cmd.action == "volume_set":
                msg = b.volume_set(int(p.get("level", 50)))
            elif cmd.action == "volume_mute":
                raw_muted = p.get("muted")
                msg = b.volume_mute(None if raw_muted is None else bool(raw_muted))
            elif cmd.action == "media_control":
                msg = b.media_control(str(p.get("command", "play_pause")))
            elif cmd.action == "brightness_change":
                msg = b.brightness_change(int(p.get("delta", 0)))
            elif cmd.action == "brightness_set":
                msg = b.brightness_set(int(p.get("level", 50)))
            elif cmd.action == "screenshot":
                include_grid = bool(p.get("include_grid", False))
                shot = b.screenshot(include_grid=include_grid)
                self.grid_mode = include_grid
                return ActionResult(ok=True, action=cmd.action, message="Captured screen" + (" with 3x3 grid" if include_grid else ""), data=shot)
            elif cmd.action == "open_drop_folder":
                msg = b.open_drop_folder()
            elif cmd.action == "power_action":
                msg = b.power_action(str(p.get("mode", "")))
            elif cmd.action == "wait":
                sec = max(0.05, min(3.0, float(p.get("seconds", 0.5))))
                time.sleep(sec)
                msg = f"Waited {sec:.1f}s"
            else:
                return ActionResult(ok=False, action=cmd.action, message=f"Unsupported action: {cmd.action}")
            return ActionResult(ok=True, action=cmd.action, message=msg)
        except Exception as exc:
            return ActionResult(ok=False, action=cmd.action, message=str(exc))

    async def confirm(self, confirm_id: str, approved: bool, emit: EventEmitter) -> None:
        cmd = self._pending_confirmations.pop(confirm_id, None)
        if cmd is None:
            await emit({"type": "error", "message": "Confirmation expired or not found"})
            return
        if not approved:
            await emit({"type": "done", "tier": "safety", "message": "Cancelled action"})
            return
        approved_cmd = cmd.model_copy(update={"confirmed": True})
        res = await asyncio.to_thread(self.execute_single, approved_cmd)
        await emit({"type": "result", "ok": res.ok, "action": res.action, "message": res.message, "tier": "safety"})
        await emit({"type": "done", "tier": "safety", "message": res.message})

    async def _dispatch_command(self, cmd: ActionCommand, tier: str, emit: EventEmitter) -> bool:
        if self._cancel_event.is_set():
            await emit({"type": "stopped", "message": "Stopped by user"})
            return False

        if cmd.requires_confirmation():
            confirm_id = secrets.token_hex(6)
            self._pending_confirmations[confirm_id] = cmd
            await emit(
                {
                    "type": "needs_confirmation",
                    "confirm_id": confirm_id,
                    "action": cmd.action,
                    "prompt": cmd.confirmation_prompt(),
                    "tier": tier,
                }
            )
            return False

        res = await asyncio.to_thread(self.execute_single, cmd)
        if res.action == "screenshot" and res.ok and res.data:
            await emit({"type": "screenshot", **res.data, "message": res.message})
        await emit(
            {
                "type": "result",
                "ok": res.ok,
                "action": res.action,
                "message": res.message,
                "tier": tier,
            }
        )
        return res.ok

    async def handle_direct_action(self, raw_action: dict[str, Any], emit: EventEmitter) -> None:
        self.clear_cancel()
        try:
            cmd = ActionCommand.model_validate(raw_action)
        except Exception as exc:
            await emit({"type": "error", "message": f"Invalid action: {exc}"})
            return
        ok = await self._dispatch_command(cmd, tier="direct", emit=emit)
        if ok:
            await emit({"type": "done", "tier": "direct", "message": f"Completed {cmd.action}"})

    async def handle_voice(self, text: str, emit: EventEmitter, include_screenshot: bool = False) -> None:
        self.clear_cancel()
        utterance = text.strip()
        if not utterance:
            await emit({"type": "error", "message": "Empty voice command"})
            return

        # Tier 1: Instant offline rules
        planned = parse_voice_command(utterance, grid_mode=self.grid_mode, step_size=self.config.default_step_px)
        if planned:
            await emit({"type": "status", "tier": "offline", "message": f"Offline rule matched ({len(planned)} step(s))"})
            for cmd in planned:
                ok = await self._dispatch_command(cmd, tier="offline", emit=emit)
                if not ok:
                    return
            await emit({"type": "done", "tier": "offline", "message": "Done"})
            return

        # Tier 2 / 3: Free AI agentic loop (Ollama local or Gemini/Groq/OpenRouter free)
        history: list[str] = []
        max_steps = max(1, min(10, self.config.max_agent_steps))
        await emit({"type": "status", "tier": "ai", "message": "Planning with free AI..."})

        for step in range(1, max_steps + 1):
            if self._cancel_event.is_set():
                await emit({"type": "stopped", "message": "Stopped by user"})
                return

            ctx = await asyncio.to_thread(self.backend.get_context)
            shot_b64: str | None = None
            if include_screenshot and self.config.ai_mode in ("gemini", "auto") and self.config.gemini_api_key:
                try:
                    shot = await asyncio.to_thread(self.backend.screenshot, False)
                    shot_b64 = shot.get("image_jpeg_b64")
                except Exception:
                    shot_b64 = None

            try:
                plan = await asyncio.to_thread(self.planner.plan_step, utterance, ctx, history, shot_b64)
            except Exception as exc:
                await emit({"type": "error", "message": str(exc)})
                return

            await emit({"type": "status", "tier": plan.provider, "message": f"Step {step}: {plan.reply}"})

            if not plan.actions:
                await emit({"type": "done", "tier": plan.provider, "message": plan.reply})
                return

            for cmd in plan.actions:
                if self._cancel_event.is_set():
                    await emit({"type": "stopped", "message": "Stopped by user"})
                    return
                ok = await self._dispatch_command(cmd, tier=plan.provider, emit=emit)
                history.append(f"{cmd.action}({cmd.params}) -> {'ok' if ok else 'halted'}")
                if not ok:
                    return

            if plan.done:
                await emit({"type": "done", "tier": plan.provider, "message": plan.reply})
                return

        await emit({"type": "done", "tier": "ai", "message": f"Reached max {max_steps} steps"})
