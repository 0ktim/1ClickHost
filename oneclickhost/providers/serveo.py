"""Provider-specific OpenSSH settings."""
from oneclickhost.providers.ssh_base import SSHTunnelProvider

class ServeoTunnel(SSHTunnelProvider):
    provider_id = "serveo"
