"""Stable application constants and provider metadata."""
from typing import Any

MAX_PROVIDER_DIAGNOSTICS = 500

MAX_UI_EVENTS = 2000

MAX_PUBLIC_HEALTH_BODY = 256

MAX_AUTOMATIC_RETRY_AFTER_SECONDS = 24 * 60 * 60

PROBE_HEADER = "X-1ClickHost-Probe"

DEFAULT_PROVIDER_ID = "cloudflare"

PROVIDER_IDS = ("cloudflare", "tunnl_gg", "localhost_run", "pinggy", "serveo")

SSH_PROVIDER_IDS = ("localhost_run", "pinggy", "serveo", "tunnl_gg")

LIVE_VERIFIED_PROVIDER_IDS: set[str] = {
    "cloudflare", "tunnl_gg", "localhost_run", "pinggy", "serveo",
}

PROVIDER_LABELS = {
    "cloudflare": "Cloudflare Quick Tunnel",
    "localhost_run": "localhost.run",
    "pinggy": "Pinggy",
    "serveo": "Serveo",
    "tunnl_gg": "Tunnl.gg",
}

PROVIDER_METADATA: dict[str, dict[str, Any]] = {
    "cloudflare": {"host": "", "port": 0, "suffixes": ("trycloudflare.com",)},
    "localhost_run": {
        "host": "localhost.run", "port": 22,
        "suffixes": ("lhr.life",),
        "fingerprints": (
            "SHA256:pG6qrBxubYfWa1Zadu/V0NUgjEDiBds/7e2xzte/QNM",
            "SHA256:FV8IMJ4IYjYUTnd6on7PqbRjaZf4c1EhhEBgeUdE94I",
        ),
        "host_key_types": ("ed25519", "rsa"),
        # Public keys whose SHA-256 fingerprints were checked against
        # https://localhost.run/docs/security, rechecked on 2026-12-01.
        "known_host_keys": {
            22: (
                "ssh-ed25519 AAAAC3NzaC1lZDI1NTE5AAAAILVqOuSMnyeGDVO1lG6EaG5In/dXABCchhmHKkuRU2s9",
                "ssh-rsa AAAAB3NzaC1yc2EAAAADAQABAAABAQC3lJnhW1oCXuAYV9IBdcJA+Vx7AHL5S/ZQvV2fhceOAPgO2kNQZla6xvUwoE4iw8lYu3zoE1KtieCU9yInWOVI6W/wFaT/ETH1tn55T2FVsK/zaxPiHZVJGLPPdEEid0vS2p1JDfc9onZ0pNSHLl1QusIOeMUyZ2bUMMLLgw46KOT9S3s/LmxgoJ3PocVUn5rVXz/Dng7Y8jYNe4IFrZOAUsi7hNBa+OYja6ceefpDvNDEJ1BdhbYfGolBdNA7f+FNl0kfaWru4Cblr843wBe2ckO/sNqgeAMXO/qH+SSgQxUXF2AgAw+TGp3yCIyYoOPvOgvcPsQziJLmDbUuQpnH",
            ),
        },
        "remote_port": "80", "username": "nokey", "arguments": ("--", "--output", "json"),
        "limits": {"speed_limited": True, "address_changes": True},
    },
    "pinggy": {
        "host": "free.pinggy.io", "port": 443,
        "suffixes": ("a.pinggy.link", "run.pinggy-free.link"),
        "fingerprints": ("SHA256:nFd5rfJMGuZXvfeRzJ/BtT3TfksAxTWMajcrHRcI7AM",),
        "host_key_types": ("rsa",),
        # Public RSA host key; its fingerprint is checked against
        # https://pinggy.io/, rechecked on 2026-12-01.
        "known_host_keys": {
            443: (
                "ssh-rsa AAAAB3NzaC1yc2EAAAADAQABAAACAQDF0YJigZJU62vn4rsKGRjIRTtMe/suc3d4YDe0iIvFzLMuaN78oxhWn9Uqefe1gN++dYVssspsgsvTXTTBcxxo3WoFeNr1z/+osJ45+Yxoa0pbaJdAwbr8CqjDa96r9/AhAXHoKncAByEOSiXfdWCXf84YC+Hu48/gZOqSZ3VqPz+nNGFByJcqYJ+jSELSqCNWVLWFxx7vH270Kymw2XkdOW47zzDNO7X4uByxHfaZMgI6phoaNglGizM0VNMQPL5GbspVGejFQE85QJbX3oF8vuCYnM+OMkwopHG+muh6Tro8+fm6G/fcmu34YJNbU3oaTdW1YPqvcKFX1AuIY9CA5lLZR9A1rOJ+fd4JEYaoTxwUN2ZPcrf7JEnvHmcV9hmupTSllJzLk4smDpl5PSknDm68/h/z/ZmaDlunGsHnn397fwCwS7sO9Q1yIuZ+Bri0td7+N2EK1mvM/qsnrSauOymcmqYVy6TLiejHdoVl8+lKqatkTxyFf/3MP8ylCKSoP0SJZratcU1n+0EciG+IjEzdPZ/1tuJZhBWqOUbYfUl+WgovH+J+AQKtoNzPP+fLtLNcmLEhx99N2y5l7A8IOlyy41Minq4N7V5X8Q7QHhEoocatNNn5JRYe/25P9aQelF0ItMD0PEmf8rIHWMqbwnwQ8pVVdDhE6mwhDskBIw==",
            ),
        },
        "remote_port": "0", "username": "", "arguments": (),
        "limits": {"max_session_seconds": 3600, "address_changes": True, "browser_interstitial": True},
    },
    "serveo": {
        "host": "serveo.net", "port": 22, "ports": (22, 443),
        # Anonymous HTTP tunnel URLs are currently issued below
        # serveousercontent.com; older documented/generated hosts may use
        # serveo.net. Reserved Serveo control hosts are rejected separately.
        "suffixes": ("serveo.net", "serveousercontent.com"),
        "reserved_hosts": ("console.serveo.net", "status.serveo.net", "docs.serveo.net", "www.serveo.net"),
        "fingerprints": ("SHA256:GnmVK+70U6GqbupoV+gg7LnHHUsW1IjrK0cLqvDJxIk",),
        "host_key_types": ("ed25519",),
        # https://serveo.net/docs/, rechecked on 2026-12-01.
        # Same published ED25519 fingerprint is used by Serveo on both
        # documented SSH ports. The known_hosts host token still differs.
        "known_host_keys": {
            22: (
                "ssh-ed25519 AAAAC3NzaC1lZDI1NTE5AAAAIGX8CMtRKSA58fmA3I6oat6+7Z6VUwGbzYUE5FVrA3g1",
            ),
            443: (
                "ssh-ed25519 AAAAC3NzaC1lZDI1NTE5AAAAIGX8CMtRKSA58fmA3I6oat6+7Z6VUwGbzYUE5FVrA3g1",
            ),
        },
        "remote_port": "80", "username": "", "arguments": (),
        "limits": {"max_concurrent_tunnels": 3, "browser_interstitial": True, "exposes_client_ip": True},
    },
    "tunnl_gg": {
        "host": "proxy.tunnl.gg", "port": 22,
        "suffixes": ("tunnl.gg",),
        "fingerprints": ("SHA256:5uQ6VobmUpY4wyMmm5jnAwFtt3aX06WYDDM4ER+2WUw",),
        "host_key_types": ("ed25519",),
        # https://tunnl.gg/docs, rechecked on 2026-12-01. Use only its random
        # anonymous URL mode; stable URLs require an account and registered key.
        "known_host_keys": {
            22: (
                "ssh-ed25519 AAAAC3NzaC1lZDI1NTE5AAAAIN3HFkIcqgWI6Sa1E31KiUbcfcrX/5MZl4LnaQnUYL8K",
            ),
        },
        "remote_port": "80", "username": "", "arguments": ("output=json",),
        "limits": {"max_concurrent_tunnels": 3, "max_session_seconds": 86400,
                   "idle_seconds": 7200, "daily_bytes": 5 * 1024**3,
                   "browser_interstitial": True, "address_changes": True},
    },
}
