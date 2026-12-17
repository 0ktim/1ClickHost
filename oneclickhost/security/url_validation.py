"""Strict URL validation shared by tunnel providers.

Provider output is untrusted text. URL extraction therefore keeps the entire
candidate token intact so ``urlsplit`` can reject credentials and lookalike
hosts instead of accepting a valid-looking prefix.
"""
from __future__ import annotations

import ipaddress
import re
import urllib.parse

from oneclickhost.constants import PROVIDER_METADATA


_ANSI_ESCAPE = re.compile(r"\x1b\[[0-?]*[ -/]*[@-~]")
_URL_TOKEN = re.compile(r"https://[^\s\"'<>]+", re.IGNORECASE)
_TRAILING_PUNCTUATION = "\"'.,;:)]}"


def validate_provider_public_url(provider_id: str, url: str) -> bool:
    """Accept only a complete HTTPS origin on the selected provider's suffix."""
    metadata = PROVIDER_METADATA.get(provider_id)
    if not metadata or not isinstance(url, str) or not url:
        return False
    # Reject ambiguous URL parser inputs before urlsplit normalizes some of
    # them. Provider public domains are ASCII DNS names and need no escaping.
    if any(ord(char) <= 0x20 or ord(char) >= 0x7F for char in url) or "\\" in url:
        return False
    try:
        parsed = urllib.parse.urlsplit(url)
        hostname = parsed.hostname or ""
        if (
            parsed.scheme.casefold() != "https"
            or not hostname
            or parsed.username is not None
            or parsed.password is not None
            or parsed.port is not None
            or parsed.query
            or parsed.fragment
            or parsed.path not in ("", "/")
            or parsed.netloc.endswith(":")
        ):
            return False
        hostname = hostname.casefold()
        try:
            ipaddress.ip_address(hostname)
            return False
        except ValueError:
            pass
        labels = hostname.split(".")
        if hostname in {str(item).casefold() for item in metadata.get("reserved_hosts", ())}:
            return False
        if len(hostname) > 253 or any(
            not re.fullmatch(r"[a-z0-9](?:[a-z0-9-]{0,61}[a-z0-9])?", label)
            for label in labels
        ):
            return False
        if provider_id == "cloudflare" and hostname == "api.trycloudflare.com":
            return False
        return any(hostname.endswith("." + str(suffix).casefold()) and hostname != str(suffix).casefold()
                   for suffix in metadata.get("suffixes", ()))
    except (TypeError, ValueError):
        return False


def parse_provider_public_url(provider_id: str, text: str) -> str:
    """Extract the first complete, validated HTTPS token from bounded output."""
    value = _ANSI_ESCAPE.sub("", str(text)).replace("\\/", "/")
    for match in _URL_TOKEN.finditer(value):
        # These characters are output delimiters after an origin. Credentials,
        # backslashes, internal punctuation and extra host labels remain part
        # of the candidate and are rejected by the full validator.
        candidate = match.group(0).rstrip(_TRAILING_PUNCTUATION)
        if candidate and validate_provider_public_url(provider_id, candidate):
            return candidate
    return ""
