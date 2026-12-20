"""UDP auto-discovery responder so the Android app finds the laptop on a hotspot."""

from __future__ import annotations

import json
import socket
import threading
from typing import Callable

from .config import AgentConfig, detect_lan_ip

DISCOVERY_REQUEST = b"VOICE_PC_DISCOVER_V1"


class DiscoveryResponder:
    """Listens on UDP port and replies with non-sensitive connection metadata."""

    def __init__(self, config: AgentConfig, ip_provider: Callable[[], str] = detect_lan_ip) -> None:
        self.config = config
        self.ip_provider = ip_provider
        self._stop_event = threading.Event()
        self._thread: threading.Thread | None = None
        self._sock: socket.socket | None = None

    def start(self) -> None:
        if self._thread and self._thread.is_alive():
            return
        self._stop_event.clear()
        self._thread = threading.Thread(target=self._run, name="vpc-udp-discovery", daemon=True)
        self._thread.start()

    def stop(self) -> None:
        self._stop_event.set()
        if self._sock is not None:
            try:
                self._sock.close()
            except OSError:
                pass
        if self._thread:
            self._thread.join(timeout=1.5)

    def _run(self) -> None:
        sock = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
        self._sock = sock
        try:
            sock.setsockopt(socket.SOL_SOCKET, socket.SO_REUSEADDR, 1)
            sock.setsockopt(socket.SOL_SOCKET, socket.SO_BROADCAST, 1)
            sock.bind(("0.0.0.0", self.config.discovery_port))
            sock.settimeout(0.5)
        except OSError as exc:
            print(f"[discovery] UDP port {self.config.discovery_port} unavailable: {exc}")
            return

        while not self._stop_event.is_set():
            try:
                data, addr = sock.recvfrom(1024)
            except socket.timeout:
                continue
            except OSError:
                break

            if not data or not data.strip().startswith(DISCOVERY_REQUEST):
                continue

            reply = {
                "service": "voice_pc_control",
                "v": 1,
                "name": self.config.device_name,
                "ip": self.ip_provider(),
                "port": self.config.http_port,
                "requires_token": True,
            }
            try:
                sock.sendto(json.dumps(reply).encode("utf-8"), addr)
            except OSError:
                continue
