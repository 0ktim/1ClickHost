"""Provider-specific OpenSSH settings."""
from oneclickhost.providers.ssh_base import SSHTunnelProvider

class PinggyTunnel(SSHTunnelProvider):
    provider_id = "pinggy"
