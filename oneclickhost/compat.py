"""Explicit compatibility exports for the former single-file application API."""
import random
import subprocess
import time
import urllib
import webbrowser

import customtkinter as ctk

from oneclickhost.constants import (
    DEFAULT_PROVIDER_ID,
    LIVE_VERIFIED_PROVIDER_IDS,
    MAX_PROVIDER_DIAGNOSTICS,
    MAX_PUBLIC_HEALTH_BODY,
    PROBE_HEADER,
    PROVIDER_IDS,
    PROVIDER_LABELS,
    PROVIDER_METADATA,
    SSH_PROVIDER_IDS,
)
from oneclickhost.core.events import BoundedEventQueue
from oneclickhost.core.health_check import (
    HealthRequestError,
    NoRedirectHandler,
    bounded_https_get,
    is_cloudflare_rate_limit_signal,
    is_http_status,
    is_transient_public_route_failure,
    urllib_proxy_summary,
)
from oneclickhost.core.site_manager import SiteManager
from oneclickhost.core.site_session import SiteSession
from oneclickhost.core.utils import parse_retry_after
from oneclickhost.localization.translator import BG, EN
from oneclickhost.paths import ASSETS_DIR, BIN_DIR, EXAMPLE_DIR
from oneclickhost.providers.base import TunnelProvider
from oneclickhost.providers.cloudflare import CloudflareTunnelManager
from oneclickhost.providers.localhost_run import LocalhostRunTunnel
from oneclickhost.providers.pinggy import PinggyTunnel
from oneclickhost.providers.registry import SSH_PROVIDER_CLASSES, create_tunnel_provider
from oneclickhost.providers.serveo import ServeoTunnel
from oneclickhost.providers.ssh_base import SSHTunnelProvider, validate_local_forward_target
from oneclickhost.providers.tunnl_gg import TunnlGGTunnel
from oneclickhost.security.host_keys import SSHHostKeyStore
from oneclickhost.security.redaction import redact_diagnostic_text
from oneclickhost.security.url_validation import parse_provider_public_url, validate_provider_public_url
from oneclickhost.server.file_security import SecurityManager
from oneclickhost.server.static_server import StaticWebServer
from oneclickhost.storage.log_manager import LogManager
from oneclickhost.storage.settings import DEFAULT_SETTINGS, SettingsManager
from oneclickhost.storage.site_store import SiteStore
from oneclickhost.system.cloudflared_installer import CloudflaredInstaller
from oneclickhost.system.openssh import OpenSSHClientManager
from oneclickhost.system.windows_jobs import WindowsJobProcess
from oneclickhost.ui.components import github_icon_image, navigation_icon_image, open_creator_github
from oneclickhost.ui.main_window import OneClickHostApp
from oneclickhost.version import (
    APP_AUTHOR,
    APP_COPYRIGHT,
    APP_GITHUB,
    APP_NAME,
    APP_SLOGAN,
    APP_USER_AGENT_VERSION,
)


__all__ = [
    "APP_AUTHOR", "APP_COPYRIGHT", "APP_GITHUB", "APP_NAME", "APP_SLOGAN",
    "APP_USER_AGENT_VERSION", "ASSETS_DIR", "BIN_DIR", "BG", "EN",
    "bounded_https_get", "BoundedEventQueue", "CloudflaredInstaller",
    "CloudflareTunnelManager", "create_tunnel_provider", "ctk",
    "DEFAULT_PROVIDER_ID", "DEFAULT_SETTINGS", "EXAMPLE_DIR", "github_icon_image",
    "HealthRequestError", "is_cloudflare_rate_limit_signal", "is_http_status",
    "is_transient_public_route_failure", "LIVE_VERIFIED_PROVIDER_IDS",
    "LocalhostRunTunnel", "LogManager", "MAX_PROVIDER_DIAGNOSTICS",
    "MAX_PUBLIC_HEALTH_BODY", "navigation_icon_image", "NoRedirectHandler",
    "open_creator_github", "OpenSSHClientManager", "parse_provider_public_url",
    "parse_retry_after", "PinggyTunnel", "PROBE_HEADER", "PROVIDER_IDS",
    "PROVIDER_LABELS", "PROVIDER_METADATA", "random", "redact_diagnostic_text",
    "SecurityManager", "ServeoTunnel", "SettingsManager", "SiteManager",
    "SiteSession", "SiteStore", "SSH_PROVIDER_CLASSES", "SSH_PROVIDER_IDS",
    "SSHHostKeyStore", "SSHTunnelProvider", "StaticWebServer", "subprocess",
    "time", "TunnlGGTunnel", "TunnelProvider", "urllib", "urllib_proxy_summary",
    "validate_local_forward_target", "validate_provider_public_url", "webbrowser",
    "WindowsJobProcess", "OneClickHostApp",
]
