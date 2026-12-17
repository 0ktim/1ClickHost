"""Single source of truth for project resources and local user data paths."""
import sys
from pathlib import Path

PROJECT_ROOT = Path(__file__).resolve().parents[1]
APP_DIR = Path(sys.executable).resolve().parent if getattr(sys, "frozen", False) else PROJECT_ROOT
PACKAGE_ROOT = Path(__file__).resolve().parent
RESOURCE_ROOT = APP_DIR
ASSETS_DIR = RESOURCE_ROOT / "assets"
BIN_DIR = APP_DIR / "bin"
DATA_DIR = APP_DIR / "data"
LOG_DIR = APP_DIR / "logs"
LOGS_DIR = LOG_DIR
LICENSES_DIR = RESOURCE_ROOT / "licenses"
EXAMPLE_DIR = RESOURCE_ROOT / "example_site"
SETTINGS_PATH = DATA_DIR / "settings.json"
SETTINGS_FILE = SETTINGS_PATH
SITES_PATH = DATA_DIR / "sites.json"
SITES_FILE = SITES_PATH
SSH_DATA_DIR = DATA_DIR / ".ssh"
SSH_CONFIG_PATH = SSH_DATA_DIR / "config"
SSH_KNOWN_HOSTS_PATH = SSH_DATA_DIR / "known_hosts"
KNOWN_HOSTS_DIR = SSH_DATA_DIR
CLOUDFLARED_PATH = BIN_DIR / "cloudflared.exe"
