"""Provider interface used by independent site sessions."""
import threading
from pathlib import Path
from typing import Any, Callable
from oneclickhost.security.url_validation import validate_provider_public_url

class TunnelProvider:
    def start(self, local_url: str, timeout: float, cancelled: threading.Event) -> str:
        raise NotImplementedError

    def stop(self) -> None:
        raise NotImplementedError

    def alive(self) -> bool:
        raise NotImplementedError

    def wait_for_connection(self, timeout: float, cancelled: threading.Event) -> tuple[bool, str]:
        return self.alive(), "Tunnel process is active."

    def validate_public_url(self, url: str) -> bool:
        return validate_provider_public_url(getattr(self, "provider_id", ""), url)

    def get_public_url(self) -> str:
        return str(getattr(self, "url", ""))

    def get_transport_name(self) -> str:
        return str(getattr(self, "connection_protocol", "")) or "unknown"

    def get_capabilities(self) -> dict[str, Any]:
        return {}

    def get_health_probe_headers(self) -> dict[str, str]:
        return {}

    def get_limits(self) -> dict[str, Any]:
        return {}

    def get_exit_reason(self) -> str:
        return "Tunnel process exited."

    def set_exit_callback(self, callback: Callable[[], None] | None) -> None:
        self._exit_callback = callback
