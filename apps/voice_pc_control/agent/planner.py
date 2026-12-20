"""Tier 2 (Ollama local offline) & Tier 3 (Gemini/Groq/OpenRouter free) AI planner."""

from __future__ import annotations

import json
import re
import urllib.error
import urllib.request
from dataclasses import dataclass
from typing import Any

from .config import AgentConfig
from .protocol import ActionCommand, ToolCatalog

SYSTEM_PROMPT = f"""You are a concise Windows PC voice-control agent.
Translate the user's request into safe structured actions ONLY from the schema below.
Respond with STRICT JSON matching this exact object:
{{
  "done": true|false,
  "reply": "short human-readable status message",
  "actions": [
    {{"action": "<action_name>", "params": {{...}}, "reason": "short step note"}}
  ]
}}
Rules:
- Never output shell commands or markdown outside JSON.
- Prefer direct tools (windows_search, open_app, click_ui, type_text, hotkey, grid_click).
- Use at most 3 actions per turn.
- If the task is complete or cannot be done safely, set "done": true and "actions": [].
- For destructive power actions (shutdown/restart/sleep), still emit the action; the app asks the user to confirm.

{ToolCatalog.prompt_schema()}
"""


@dataclass
class PlanResponse:
    provider: str
    done: bool
    reply: str
    actions: list[ActionCommand]


def extract_json_object(raw_text: str) -> dict[str, Any]:
    """Extract and parse a JSON object from LLM text (handles markdown code fences)."""
    cleaned = raw_text.strip()
    fence = re.search(r"```(?:json)?\s*(\{.*?\})\s*```", cleaned, flags=re.DOTALL | re.IGNORECASE)
    if fence:
        cleaned = fence.group(1).strip()
    else:
        start = cleaned.find("{")
        end = cleaned.rfind("}")
        if start != -1 and end > start:
            cleaned = cleaned[start : end + 1]
    parsed = json.loads(cleaned)
    if not isinstance(parsed, dict):
        raise ValueError("AI response must be a JSON object")
    return parsed


def parse_plan_response(provider: str, raw_text: str) -> PlanResponse:
    data = extract_json_object(raw_text)
    raw_actions = data.get("actions", [])
    if not isinstance(raw_actions, list):
        raw_actions = []
    actions: list[ActionCommand] = []
    for item in raw_actions[:4]:
        if isinstance(item, dict) and "action" in item:
            actions.append(ActionCommand.model_validate(item))
    return PlanResponse(
        provider=provider,
        done=bool(data.get("done", not actions)),
        reply=str(data.get("reply", "")).strip() or "Executed planned step",
        actions=actions,
    )


def _http_post_json(url: str, payload: dict[str, Any], headers: dict[str, str], timeout: float = 20.0) -> dict[str, Any]:
    req = urllib.request.Request(
        url,
        data=json.dumps(payload).encode("utf-8"),
        headers={"Content-Type": "application/json", **headers},
        method="POST",
    )
    with urllib.request.urlopen(req, timeout=timeout) as resp:
        return json.loads(resp.read().decode("utf-8"))


class FreeAiPlanner:
    """Routes complex voice commands to zero-cost local or cloud free-tier AI."""

    def __init__(self, config: AgentConfig) -> None:
        self.config = config

    def candidate_providers(self) -> list[str]:
        mode = self.config.ai_mode
        if mode == "offline":
            return []
        if mode == "ollama":
            return ["ollama"]
        if mode == "gemini":
            return ["gemini"] if self.config.gemini_api_key else []
        if mode == "groq":
            return ["groq"] if self.config.groq_api_key else []
        if mode == "openrouter":
            return ["openrouter"] if self.config.openrouter_api_key else []
        # auto: prefer free local offline Ollama first, then any configured free cloud key.
        order: list[str] = ["ollama"]
        if self.config.gemini_api_key:
            order.append("gemini")
        if self.config.groq_api_key:
            order.append("groq")
        if self.config.openrouter_api_key:
            order.append("openrouter")
        return order

    def plan_step(
        self,
        utterance: str,
        context: dict[str, Any],
        history: list[str],
        screenshot_b64: str | None = None,
    ) -> PlanResponse:
        user_prompt = json.dumps(
            {
                "user_command": utterance,
                "active_window": context.get("active_window", ""),
                "visible_ui_elements": context.get("ui_elements", [])[:25],
                "steps_already_done": history[-6:],
            }
        )
        errors: list[str] = []
        for provider in self.candidate_providers():
            try:
                if provider == "ollama":
                    raw = self._call_ollama(user_prompt)
                elif provider == "gemini":
                    raw = self._call_gemini(user_prompt, screenshot_b64=screenshot_b64)
                elif provider == "groq":
                    raw = self._call_openai_compat(
                        "https://api.groq.com/openai/v1/chat/completions",
                        self.config.groq_api_key,
                        self.config.groq_model,
                        user_prompt,
                    )
                elif provider == "openrouter":
                    raw = self._call_openai_compat(
                        "https://openrouter.ai/api/v1/chat/completions",
                        self.config.openrouter_api_key,
                        self.config.openrouter_model,
                        user_prompt,
                    )
                else:
                    continue
                return parse_plan_response(provider, raw)
            except Exception as exc:
                errors.append(f"{provider}: {exc}")

        if not errors:
            raise RuntimeError(
                "Command wasn't matched by offline rules and no free AI provider is active. "
                "Start Ollama locally or add a free Gemini/Groq/OpenRouter key in .env."
            )
        raise RuntimeError(f"Free AI providers unavailable ({'; '.join(errors)})")

    def _call_ollama(self, user_prompt: str) -> str:
        url = f"{self.config.ollama_url}/api/chat"
        payload = {
            "model": self.config.ollama_model,
            "stream": False,
            "format": "json",
            "messages": [
                {"role": "system", "content": SYSTEM_PROMPT},
                {"role": "user", "content": user_prompt},
            ],
        }
        data = _http_post_json(url, payload, headers={}, timeout=25.0)
        return str(data["message"]["content"])

    def _call_gemini(self, user_prompt: str, screenshot_b64: str | None = None) -> str:
        model = self.config.gemini_model
        url = f"https://generativelanguage.googleapis.com/v1beta/models/{model}:generateContent"
        parts: list[dict[str, Any]] = [{"text": f"{SYSTEM_PROMPT}\n\nRequest:\n{user_prompt}"}]
        if screenshot_b64:
            parts.append({"inline_data": {"mime_type": "image/jpeg", "data": screenshot_b64}})
        payload = {
            "contents": [{"role": "user", "parts": parts}],
            "generationConfig": {"responseMimeType": "application/json", "temperature": 0.1},
        }
        data = _http_post_json(url, payload, headers={"x-goog-api-key": self.config.gemini_api_key}, timeout=20.0)
        return str(data["candidates"][0]["content"]["parts"][0]["text"])

    def _call_openai_compat(self, url: str, api_key: str, model: str, user_prompt: str) -> str:
        payload = {
            "model": model,
            "temperature": 0.1,
            "response_format": {"type": "json_object"},
            "messages": [
                {"role": "system", "content": SYSTEM_PROMPT},
                {"role": "user", "content": user_prompt},
            ],
        }
        data = _http_post_json(url, payload, headers={"Authorization": f"Bearer {api_key}"}, timeout=20.0)
        return str(data["choices"][0]["message"]["content"])
