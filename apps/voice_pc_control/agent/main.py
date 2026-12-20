"""FastAPI HTTP + WebSocket server for Voice PC Control (Windows Agent)."""

from __future__ import annotations

import argparse
import asyncio
import hmac
import json
import re
import sys
import time
from collections import defaultdict
from contextlib import asynccontextmanager
from pathlib import Path
from typing import Any

from fastapi import FastAPI, HTTPException, Query, Request, WebSocket, WebSocketDisconnect
from pydantic import BaseModel

from .config import AgentConfig, detect_lan_ip
from .discovery import DiscoveryResponder
from .executor import ActionExecutor
from .windows_backend import DesktopBackend, WindowsBackend

MAX_UPLOAD_BYTES = 2 * 1024 * 1024 * 1024  # 2 GB safety cap


def sanitize_upload_filename(raw_name: str) -> str:
    """Prevent path traversal and Windows-illegal filename characters."""
    name = raw_name.replace("\\", "/").split("/")[-1].strip()
    name = re.sub(r'[<>:"/\\|?*\x00-\x1f]', "_", name)
    name = name.lstrip(".").strip()
    if not name:
        name = f"drop_{int(time.time())}.bin"
    return name[:180]


def _unique_drop_path(drop_dir: Path, filename: str) -> Path:
    candidate = drop_dir / filename
    if not candidate.exists():
        return candidate
    stem = candidate.stem
    suffix = candidate.suffix
    for idx in range(1, 1000):
        alt = drop_dir / f"{stem} ({idx}){suffix}"
        if not alt.exists():
            return alt
    return drop_dir / f"{stem}_{int(time.time())}{suffix}"


class PairRequest(BaseModel):
    pin: str


class _PairRateLimiter:
    def __init__(self, max_attempts: int = 5, window_sec: float = 60.0) -> None:
        self.max_attempts = max_attempts
        self.window_sec = window_sec
        self._failures: dict[str, list[float]] = defaultdict(list)

    def is_blocked(self, client_ip: str) -> bool:
        now = time.monotonic()
        recent = [t for t in self._failures[client_ip] if now - t < self.window_sec]
        self._failures[client_ip] = recent
        return len(recent) >= self.max_attempts

    def record_failure(self, client_ip: str) -> None:
        self._failures[client_ip].append(time.monotonic())

    def reset(self, client_ip: str) -> None:
        self._failures.pop(client_ip, None)


def create_app(
    config: AgentConfig | None = None,
    backend: DesktopBackend | None = None,
    enable_discovery: bool = True,
) -> FastAPI:
    cfg = config or AgentConfig.load()
    desk = backend or WindowsBackend()
    executor = ActionExecutor(cfg, desk)
    discovery = DiscoveryResponder(cfg) if enable_discovery else None
    rate_limiter = _PairRateLimiter()

    @asynccontextmanager
    async def lifespan(_app: FastAPI):
        if discovery is not None:
            discovery.start()
        yield
        if discovery is not None:
            discovery.stop()

    app = FastAPI(title="Voice PC Control Agent", version="1.0.0", lifespan=lifespan)
    app.state.config = cfg
    app.state.executor = executor

    @app.get("/health")
    async def health() -> dict[str, Any]:
        return {
            "status": "ok",
            "service": "voice_pc_control",
            "name": cfg.device_name,
            "ai_mode": cfg.ai_mode,
        }

    @app.post("/pair")
    async def pair(req: PairRequest, request: Request) -> dict[str, Any]:
        client_ip = request.client.host if request.client else "unknown"
        if rate_limiter.is_blocked(client_ip):
            raise HTTPException(status_code=429, detail="Too many failed PIN attempts. Wait 60 seconds.")
        if not hmac.compare_digest(req.pin.strip(), cfg.pin):
            rate_limiter.record_failure(client_ip)
            raise HTTPException(status_code=403, detail="Invalid pairing PIN")
        rate_limiter.reset(client_ip)
        return {
            "ok": True,
            "name": cfg.device_name,
            "token": cfg.token,
            "port": cfg.http_port,
            "ai_mode": cfg.ai_mode,
            "available_providers": cfg.available_ai_providers(),
        }

    def _verify_request_token(request: Request, query_token: str) -> None:
        auth = request.headers.get("authorization", "")
        header_token = auth[7:].strip() if auth.lower().startswith("bearer ") else ""
        candidate = header_token or query_token
        if not candidate or not hmac.compare_digest(candidate, cfg.token):
            raise HTTPException(status_code=401, detail="Unauthorized")

    @app.post("/upload")
    async def upload_file(
        request: Request,
        filename: str = Query(default=""),
        token: str = Query(default=""),
    ) -> dict[str, Any]:
        _verify_request_token(request, token)
        safe_name = sanitize_upload_filename(filename or request.headers.get("x-filename", ""))
        drop_dir = Path.home() / "Downloads" / "VoicePCDrop"
        drop_dir.mkdir(parents=True, exist_ok=True)
        dest = _unique_drop_path(drop_dir, safe_name)

        total = 0
        try:
            with dest.open("wb") as fh:
                async for chunk in request.stream():
                    total += len(chunk)
                    if total > MAX_UPLOAD_BYTES:
                        raise HTTPException(status_code=413, detail="File exceeds 2 GB limit")
                    fh.write(chunk)
        except HTTPException:
            if dest.exists():
                dest.unlink(missing_ok=True)
            raise
        except Exception as exc:
            if dest.exists():
                dest.unlink(missing_ok=True)
            raise HTTPException(status_code=500, detail=f"Upload failed: {exc}") from exc

        return {
            "ok": True,
            "filename": dest.name,
            "bytes": total,
            "saved_to": str(dest),
        }

    @app.get("/drops")
    async def list_drops(request: Request, token: str = Query(default="")) -> dict[str, Any]:
        _verify_request_token(request, token)
        drop_dir = Path.home() / "Downloads" / "VoicePCDrop"
        if not drop_dir.is_dir():
            return {"folder": str(drop_dir), "files": []}
        items = []
        for entry in sorted(drop_dir.iterdir(), key=lambda p: p.stat().st_mtime, reverse=True)[:30]:
            if entry.is_file():
                items.append({"name": entry.name, "bytes": entry.stat().st_size})
        return {"folder": str(drop_dir), "files": items}

    @app.get("/ollama/models")
    async def ollama_models(request: Request, token: str = Query(default="")) -> dict[str, Any]:
        _verify_request_token(request, token)
        import urllib.request

        url = f"{cfg.ollama_url}/api/tags"
        try:
            with urllib.request.urlopen(url, timeout=5.0) as resp:
                data = json.loads(resp.read().decode("utf-8"))
            models = [m["name"] for m in data.get("models", []) if isinstance(m, dict) and "name" in m]
            return {"ok": True, "url": cfg.ollama_url, "active_model": cfg.ollama_model, "models": models}
        except Exception as exc:
            return {"ok": False, "url": cfg.ollama_url, "active_model": cfg.ollama_model, "models": [], "error": str(exc)}

    @app.websocket("/ws")
    async def websocket_endpoint(websocket: WebSocket, token: str = Query(default="")) -> None:
        if not token or not hmac.compare_digest(token, cfg.token):
            await websocket.close(code=4401, reason="Unauthorized")
            return

        await websocket.accept()
        send_lock = asyncio.Lock()
        active_task: asyncio.Task[None] | None = None

        async def emit(event: dict[str, Any]) -> None:
            async with send_lock:
                await websocket.send_json(event)

        await emit(
            {
                "type": "welcome",
                "name": cfg.device_name,
                "ai_mode": cfg.ai_mode,
                "available_providers": cfg.available_ai_providers(),
                "step_px": cfg.default_step_px,
            }
        )

        async def _run_task(coro: Any) -> None:
            try:
                await coro
            except WebSocketDisconnect:
                return
            except Exception as exc:
                try:
                    await emit({"type": "error", "message": str(exc)})
                except Exception:
                    pass

        try:
            while True:
                raw = await websocket.receive_text()
                try:
                    msg = json.loads(raw)
                except json.JSONDecodeError:
                    await emit({"type": "error", "message": "Invalid JSON message"})
                    continue

                if not isinstance(msg, dict):
                    await emit({"type": "error", "message": "Message must be a JSON object"})
                    continue

                msg_type = str(msg.get("type", "")).lower().strip()

                if msg_type == "ping":
                    await emit({"type": "pong", "ts": msg.get("ts")})
                elif msg_type == "cancel" or msg_type == "stop":
                    executor.cancel()
                    await emit({"type": "stopped", "message": "Stop signal sent"})
                elif msg_type == "voice":
                    text = str(msg.get("text", ""))
                    include_ss = bool(msg.get("include_screenshot", False))
                    if active_task and not active_task.done():
                        executor.cancel()
                        await asyncio.sleep(0.05)
                    active_task = asyncio.create_task(_run_task(executor.handle_voice(text, emit, include_ss)))
                elif msg_type == "action":
                    payload = msg.get("command") or {
                        "action": msg.get("action"),
                        "params": msg.get("params", {}),
                        "confirmed": bool(msg.get("confirmed", False)),
                    }
                    # Execute lightweight pointer moves inline for zero-jitter touchpad feel.
                    if isinstance(payload, dict) and payload.get("action") in {"move_cursor_rel", "scroll"}:
                        await executor.handle_direct_action(payload, emit)
                    else:
                        active_task = asyncio.create_task(_run_task(executor.handle_direct_action(payload, emit)))
                elif msg_type == "confirm":
                    confirm_id = str(msg.get("confirm_id", ""))
                    approved = bool(msg.get("approved", False))
                    await executor.confirm(confirm_id, approved, emit)
                elif msg_type == "screenshot":
                    include_grid = bool(msg.get("include_grid", False))
                    await executor.handle_direct_action(
                        {"action": "screenshot", "params": {"include_grid": include_grid}},
                        emit,
                    )
                elif msg_type == "set_ai_mode":
                    requested = str(msg.get("mode", "")).lower().strip()
                    if requested in {"auto", "offline", "ollama", "gemini", "groq", "openrouter"}:
                        cfg.ai_mode = requested  # type: ignore[assignment]
                        cfg.save()
                        await emit({"type": "config", "ai_mode": cfg.ai_mode, "step_px": cfg.default_step_px})
                    else:
                        await emit({"type": "error", "message": f"Invalid AI mode: {requested}"})
                elif msg_type == "set_step_px":
                    try:
                        val = max(20, min(400, int(msg.get("step_px", 120))))
                        cfg.default_step_px = val
                        cfg.save()
                        await emit({"type": "config", "ai_mode": cfg.ai_mode, "step_px": cfg.default_step_px})
                    except (TypeError, ValueError):
                        await emit({"type": "error", "message": "Invalid step_px value"})
                elif msg_type == "set_ollama":
                    new_url = str(msg.get("url", "")).strip().rstrip("/")
                    new_model = str(msg.get("model", "")).strip()
                    if new_url and (new_url.startswith("http://") or new_url.startswith("https://")):
                        cfg.ollama_url = new_url
                    if new_model:
                        cfg.ollama_model = new_model
                    cfg.save()
                    await emit({
                        "type": "config",
                        "ai_mode": cfg.ai_mode,
                        "step_px": cfg.default_step_px,
                        "ollama_url": cfg.ollama_url,
                        "ollama_model": cfg.ollama_model,
                    })
                elif msg_type == "status":
                    await emit(
                        {
                            "type": "welcome",
                            "name": cfg.device_name,
                            "ai_mode": cfg.ai_mode,
                            "available_providers": cfg.available_ai_providers(),
                            "step_px": cfg.default_step_px,
                        }
                    )
                else:
                    await emit({"type": "error", "message": f"Unknown message type: {msg_type}"})
        except WebSocketDisconnect:
            executor.cancel()

    return app


def _print_banner(cfg: AgentConfig) -> None:
    ip = detect_lan_ip()
    payload = json.dumps(cfg.pairing_payload(ip))
    print("\n" + "=" * 58)
    print("  VOICE PC CONTROL AGENT  (Windows Hotspot Controller)")
    print("=" * 58)
    print(f"  Laptop Name : {cfg.device_name}")
    print(f"  Hotspot IP  : http://{ip}:{cfg.http_port}")
    print(f"  UDP Discov. : port {cfg.discovery_port} (automatic)")
    print(f"  Pairing PIN : {cfg.pin}")
    print(f"  AI Mode     : {cfg.ai_mode}  (providers: {', '.join(cfg.available_ai_providers())})")
    print("-" * 58)
    try:
        import qrcode  # type: ignore[import-not-found]

        qr = qrcode.QRCode(border=1)
        qr.add_data(payload)
        qr.make(fit=True)
        print("  Scan this QR code in the Voice PC Control Android app:\n")
        qr.print_ascii(invert=True)
    except Exception:
        print("  (Install 'qrcode' to display QR code. Use IP + PIN in app.)")
    print("=" * 58 + "\n")


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="Voice PC Control Windows Agent")
    parser.add_argument("--port", type=int, default=None, help="HTTP/WebSocket port (default 8765)")
    parser.add_argument("--reset-token", action="store_true", help="Rotate pairing token and 6-digit PIN")
    parser.add_argument("--no-discovery", action="store_true", help="Disable UDP auto-discovery")
    args = parser.parse_args(argv)

    cfg = AgentConfig.load(reset_token=args.reset_token)
    if args.port is not None:
        cfg.http_port = args.port
        cfg.save()

    _print_banner(cfg)

    import uvicorn

    app = create_app(config=cfg, enable_discovery=not args.no_discovery)
    uvicorn.run(app, host=cfg.host, port=cfg.http_port, log_level="info")
    return 0


if __name__ == "__main__":
    raise SystemExit(main(sys.argv[1:]))
