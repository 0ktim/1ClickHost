"""Provider-specific OpenSSH settings."""
from oneclickhost.providers.ssh_base import SSHTunnelProvider

class LocalhostRunTunnel(SSHTunnelProvider):
    provider_id = "localhost_run"
