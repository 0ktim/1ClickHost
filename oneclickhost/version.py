"""Central application identity and version metadata."""
APP_NAME = "1ClickHost"
APP_VERSION = "0.2.2"
RELEASE_CHANNEL = "Alpha"
RELEASE_NAME = "Modular Architecture & Startup Update"
APP_DISPLAY_VERSION = f"{APP_VERSION} {RELEASE_CHANNEL} — {RELEASE_NAME}"
APP_AUTHOR = "0ktim"
APP_GITHUB = "https://github.com/0ktim"
APP_CREATION_YEAR = 2026
APP_COPYRIGHT = f"Copyright © {APP_CREATION_YEAR} {APP_AUTHOR}"
COPYRIGHT = f"Copyright (c) {APP_CREATION_YEAR} {APP_AUTHOR}"
APP_SLOGAN = "Your PC. Your Website. Your Freedom."
APP_USER_AGENT_VERSION = APP_VERSION
HTTP_USER_AGENT = f"{APP_NAME}/{APP_VERSION}"
assert HTTP_USER_AGENT.isascii()
