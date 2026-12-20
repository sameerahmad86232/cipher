"""Configuration, persistent pairing token/PIN, and LAN IP detection."""

from __future__ import annotations

import json
import os
import secrets
import socket
from dataclasses import dataclass, field
from pathlib import Path
from typing import Literal

AiMode = Literal["auto", "offline", "ollama", "gemini", "groq", "openrouter"]

DEFAULT_CONFIG_DIR = Path.home() / ".voice_pc_control"
DEFAULT_CONFIG_FILE = DEFAULT_CONFIG_DIR / "config.json"


def _load_dotenv(env_path: Path) -> None:
    """Minimal .env loader so users don't need python-dotenv installed."""
    if not env_path.is_file():
        return
    for raw_line in env_path.read_text(encoding="utf-8").splitlines():
        line = raw_line.strip()
        if not line or line.startswith("#") or "=" not in line:
            continue
        key, value = line.split("=", 1)
        key = key.strip()
        value = value.strip().strip('"').strip("'")
        if key and key not in os.environ:
            os.environ[key] = value


def detect_lan_ip() -> str:
    """Best-effort detection of the laptop's active hotspot/LAN IPv4 address."""
    try:
        with socket.socket(socket.AF_INET, socket.SOCK_DGRAM) as sock:
            sock.settimeout(0.5)
            # No packets leave the machine for UDP connect; OS picks primary route.
            sock.connect(("10.255.255.255", 1))
            ip = sock.getsockname()[0]
            if ip and not ip.startswith("127."):
                return ip
    except OSError:
        pass
    try:
        hostname_ips = socket.gethostbyname_ex(socket.gethostname())[2]
        for ip in hostname_ips:
            if not ip.startswith("127."):
                return ip
    except OSError:
        pass
    return "127.0.0.1"


def _generate_pin() -> str:
    return f"{secrets.randbelow(1_000_000):06d}"


def _generate_token() -> str:
    return secrets.token_urlsafe(32)


@dataclass
class AgentConfig:
    host: str = "0.0.0.0"
    http_port: int = 8765
    discovery_port: int = 8766
    device_name: str = field(default_factory=lambda: socket.gethostname() or "Windows-PC")
    token: str = field(default_factory=_generate_token)
    pin: str = field(default_factory=_generate_pin)
    default_step_px: int = 120
    max_agent_steps: int = 6

    ai_mode: AiMode = "auto"
    ollama_url: str = "http://127.0.0.1:11434"
    ollama_model: str = "qwen2.5:3b"
    gemini_api_key: str = ""
    gemini_model: str = "gemini-2.5-flash"
    groq_api_key: str = ""
    groq_model: str = "llama-3.3-70b-versatile"
    openrouter_api_key: str = ""
    openrouter_model: str = "meta-llama/llama-3.3-70b-instruct:free"

    config_path: Path = field(default_factory=lambda: DEFAULT_CONFIG_FILE)

    @classmethod
    def load(cls, config_path: Path | None = None, reset_token: bool = False) -> "AgentConfig":
        agent_dir = Path(__file__).resolve().parent
        _load_dotenv(agent_dir / ".env")

        path = config_path or Path(os.environ.get("VPC_CONFIG_PATH", str(DEFAULT_CONFIG_FILE)))
        stored: dict = {}
        if path.is_file():
            try:
                stored = json.loads(path.read_text(encoding="utf-8"))
            except (json.JSONDecodeError, OSError):
                stored = {}

        token = _generate_token() if reset_token else stored.get("token") or _generate_token()
        pin = _generate_pin() if reset_token else stored.get("pin") or _generate_pin()

        raw_ai_mode = os.environ.get("VPC_AI_MODE", stored.get("ai_mode", "auto")).lower()
        valid_modes = {"auto", "offline", "ollama", "gemini", "groq", "openrouter"}
        ai_mode: AiMode = raw_ai_mode if raw_ai_mode in valid_modes else "auto"  # type: ignore[assignment]

        cfg = cls(
            host=os.environ.get("VPC_HOST", "0.0.0.0"),
            http_port=int(os.environ.get("VPC_PORT", stored.get("http_port", 8765))),
            discovery_port=int(os.environ.get("VPC_DISCOVERY_PORT", stored.get("discovery_port", 8766))),
            device_name=os.environ.get("VPC_DEVICE_NAME", stored.get("device_name", socket.gethostname() or "Windows-PC")),
            token=token,
            pin=pin,
            default_step_px=int(os.environ.get("VPC_STEP_PX", stored.get("default_step_px", 120))),
            max_agent_steps=int(os.environ.get("VPC_MAX_STEPS", stored.get("max_agent_steps", 6))),
            ai_mode=ai_mode,
            ollama_url=os.environ.get("OLLAMA_URL", stored.get("ollama_url", "http://127.0.0.1:11434")).rstrip("/"),
            ollama_model=os.environ.get("OLLAMA_MODEL", stored.get("ollama_model", "qwen2.5:3b")),
            gemini_api_key=os.environ.get("GEMINI_API_KEY", ""),
            gemini_model=os.environ.get("GEMINI_MODEL", "gemini-2.5-flash"),
            groq_api_key=os.environ.get("GROQ_API_KEY", ""),
            groq_model=os.environ.get("GROQ_MODEL", "llama-3.3-70b-versatile"),
            openrouter_api_key=os.environ.get("OPENROUTER_API_KEY", ""),
            openrouter_model=os.environ.get("OPENROUTER_MODEL", "meta-llama/llama-3.3-70b-instruct:free"),
            config_path=path,
        )
        cfg.save()
        return cfg

    def save(self) -> None:
        self.config_path.parent.mkdir(parents=True, exist_ok=True)
        payload = {
            "device_name": self.device_name,
            "http_port": self.http_port,
            "discovery_port": self.discovery_port,
            "token": self.token,
            "pin": self.pin,
            "default_step_px": self.default_step_px,
            "max_agent_steps": self.max_agent_steps,
            "ai_mode": self.ai_mode,
            "ollama_url": self.ollama_url,
            "ollama_model": self.ollama_model,
        }
        self.config_path.write_text(json.dumps(payload, indent=2), encoding="utf-8")

    def pairing_payload(self, ip: str | None = None) -> dict:
        return {
            "v": 1,
            "service": "voice_pc_control",
            "name": self.device_name,
            "ip": ip or detect_lan_ip(),
            "port": self.http_port,
            "token": self.token,
            "pin": self.pin,
        }

    def available_ai_providers(self) -> list[str]:
        providers: list[str] = ["offline"]
        if self.ollama_url:
            providers.append("ollama")
        if self.gemini_api_key:
            providers.append("gemini")
        if self.groq_api_key:
            providers.append("groq")
        if self.openrouter_api_key:
            providers.append("openrouter")
        return providers
