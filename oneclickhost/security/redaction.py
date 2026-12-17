"""Redaction for provider and health-check diagnostics."""
import ipaddress
import re

def redact_diagnostic_text(value: str) -> str:
    """Remove common secret-bearing fragments while retaining useful causes."""
    text = str(value).strip()
    text = re.sub(r"(?i)(https?://)[^/\s@]+@", r"\1[credentials-redacted]@", text)
    text = re.sub(
        r"(?i)(authorization|proxy-authorization|password|token|secret|api[_-]?key)(\s*[=:]\s*)[^\s&,;]+",
        r"\1\2[redacted]", text,
    )
    text = re.sub(r"(?i)(https?://[^?\s]+)\?[^\s]+", r"\1?[query-redacted]", text)
    def redact_ipv4(match: re.Match[str]) -> str:
        candidate = match.group(0)
        address = candidate.split(":", 1)[0]
        try:
            ipaddress.IPv4Address(address)
            return "[ip-redacted]" + (":" + candidate.split(":", 1)[1] if ":" in candidate else "")
        except ipaddress.AddressValueError:
            return candidate
    text = re.sub(r"(?<![A-Za-z0-9.])(?:\d{1,3}\.){3}\d{1,3}(?::\d{1,5})?(?!\d)", redact_ipv4, text)
    return text[:2000]
