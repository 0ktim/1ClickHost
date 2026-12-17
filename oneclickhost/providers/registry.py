"""Stable provider identifiers and constructors."""
from pathlib import Path
from typing import Any, Callable
from oneclickhost.constants import PROVIDER_IDS, SSH_PROVIDER_IDS
from oneclickhost.providers.base import TunnelProvider
from oneclickhost.providers.cloudflare import CloudflareTunnelManager
from oneclickhost.providers.localhost_run import LocalhostRunTunnel
from oneclickhost.providers.pinggy import PinggyTunnel
from oneclickhost.providers.serveo import ServeoTunnel
from oneclickhost.providers.tunnl_gg import TunnlGGTunnel
from oneclickhost.providers.ssh_base import SSHTunnelProvider, validate_local_forward_target

SSH_PROVIDER_CLASSES: dict[str, type[SSHTunnelProvider]] = {
    "localhost_run": LocalhostRunTunnel,
    "pinggy": PinggyTunnel,
    "serveo": ServeoTunnel,
    "tunnl_gg": TunnlGGTunnel,
}

def create_tunnel_provider(
    provider_id: str, site_id: str, output_callback: Callable[[str, str], None],
    cloudflared_executable: Path | None = None, cloudflare_protocol: str = "auto",
) -> TunnelProvider:
    if provider_id == "cloudflare":
        if cloudflared_executable is None:
            raise RuntimeError("Cloudflared has not been prepared for this site.")
        return CloudflareTunnelManager(cloudflared_executable, site_id, output_callback, cloudflare_protocol)
    provider_class = SSH_PROVIDER_CLASSES.get(provider_id)
    if not provider_class:
        raise RuntimeError(f"Unsupported tunnel provider identifier: {provider_id!r}.")
    return provider_class(site_id, output_callback)
