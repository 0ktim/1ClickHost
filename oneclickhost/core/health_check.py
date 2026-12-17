"""Bounded HTTPS requests and stable error classification."""
import re
import socket
import ssl
import time
import urllib.error
import urllib.parse
import urllib.request
from typing import Any
from oneclickhost.security.redaction import redact_diagnostic_text
from oneclickhost.version import APP_NAME, APP_USER_AGENT_VERSION

class NoRedirectHandler(urllib.request.HTTPRedirectHandler):
    def redirect_request(self, request_obj: Any, fp: Any, code: int, message: str, headers: Any, new_url: str) -> None:
        return None


class HealthRequestError(Exception):
    """A bounded HTTPS failure with a stable category and safe root-cause detail."""

    def __init__(self, category: str, phase: str, cause: BaseException) -> None:
        self.category = category
        self.phase = phase
        root = cause
        visited: set[int] = set()
        while id(root) not in visited:
            visited.add(id(root))
            nested = getattr(root, "reason", None)
            if not isinstance(nested, BaseException):
                nested = root.__cause__
            if not isinstance(nested, BaseException):
                break
            root = nested
        self.exception_type = type(root).__name__
        self.detail = redact_diagnostic_text(str(root) or repr(root))
        super().__init__(f"{category} during {phase} ({self.exception_type}): {self.detail}")


def _health_error_category(exc: BaseException, phase: str) -> str:
    current: BaseException | None = exc
    visited: set[int] = set()
    while current is not None and id(current) not in visited:
        visited.add(id(current))
        if isinstance(current, ssl.SSLError):
            return "TLS error"
        if isinstance(current, socket.gaierror):
            return "DNS error"
        reason = str(current).casefold()
        if "proxy" in reason or "tunnel connection failed" in reason or "407" in reason:
            return "Proxy error"
        current = getattr(current, "reason", None) or getattr(current, "__cause__", None)
    root = exc
    # Use the deepest wrapped exception (for example URLError(socket.timeout)).
    current = exc
    visited.clear()
    while current is not None and id(current) not in visited:
        visited.add(id(current))
        nested = getattr(current, "reason", None)
        if not isinstance(nested, BaseException):
            nested = current.__cause__
        if not isinstance(nested, BaseException):
            root = current
            break
        current = nested
    if isinstance(root, (TimeoutError, socket.timeout)):
        return "Read timeout" if phase == "response read" else "Connection timeout"
    if isinstance(root, ConnectionRefusedError):
        return "Connection refused"
    if isinstance(root, ConnectionResetError):
        return "Connection reset"
    if isinstance(exc, urllib.error.URLError):
        return "Network error"
    if isinstance(exc, OSError):
        return "Network error"
    return "HTTPS request error"


def is_http_status(reason: str, status: int) -> bool:
    """Match a status code as an HTTP status, never an incidental number."""
    return bool(re.search(rf"\bHTTP\s+{int(status)}\b", str(reason), flags=re.IGNORECASE))


def is_cloudflare_rate_limit_signal(text: str) -> bool:
    """Recognize explicit rate-limit wording without matching UUIDs or ports."""
    value = str(text).casefold()
    return bool(re.search(
        r"(?:http(?:\s+status)?\s+429\b|\bstatus_code\s*=\s*429\b|"
        r"\btoo many requests\b|\brate limit exceeded\b|\brate limited\b)",
        value,
    ))


def is_transient_public_route_failure(reason: str) -> bool:
    value = str(reason).casefold()
    if any(category in value for category in (
        "dns error", "connection timeout", "read timeout", "connection refused",
        "connection reset", "network error",
    )):
        return True
    return any(is_http_status(value, code) for code in (502, 503, 504, 530))


def urllib_proxy_summary(url: str) -> str:
    """Describe whether urllib will select a system proxy without leaking its URL."""
    try:
        parsed = urllib.parse.urlsplit(url)
        proxies = urllib.request.getproxies()  # Includes Windows registry proxy settings.
        proxy = proxies.get(parsed.scheme.casefold())
        if proxy and not urllib.request.proxy_bypass(parsed.hostname or ""):
            return f"system {parsed.scheme.casefold()} proxy configured"
        return "direct (no applicable urllib system proxy)"
    except Exception as exc:
        return f"proxy selection could not be inspected ({type(exc).__name__})"


def bounded_https_get(
    url: str, timeout: float, max_bytes: int, headers: dict[str, str] | None = None,
    method: str = "GET",
) -> tuple[int, Any, bytes]:
    """Fetch one HTTPS response without redirects or reading unbounded data."""
    if method not in ("GET", "HEAD"):
        raise ValueError("Only GET and HEAD requests are supported for public checks.")
    def read_limited(response: Any) -> bytes:
        content_length = response.headers.get("Content-Length", "")
        try:
            if content_length and int(content_length) > max_bytes:
                return b"\0" * (max_bytes + 1)
        except (TypeError, ValueError):
            pass
        deadline = time.monotonic() + max(0.1, timeout)
        body = bytearray()
        read_chunk = getattr(response, "read1", response.read)
        while len(body) <= max_bytes:
            remaining = deadline - time.monotonic()
            if remaining <= 0:
                raise TimeoutError("The HTTPS health response exceeded its time limit.")
            stream = getattr(response, "fp", None)
            raw_socket = getattr(getattr(stream, "raw", None), "_sock", None)
            if raw_socket is not None:
                raw_socket.settimeout(remaining)
            chunk = read_chunk(min(64 * 1024, max_bytes + 1 - len(body)))
            if not chunk:
                break
            body.extend(chunk)
        return bytes(body)

    request_headers = {
        "Accept-Encoding": "identity",
        "Cache-Control": "no-store, no-cache, must-revalidate, max-age=0",
        "Pragma": "no-cache",
        "User-Agent": f"{APP_NAME}/{APP_USER_AGENT_VERSION} health check",
    }
    if headers:
        request_headers.update(headers)
    request_obj = urllib.request.Request(
        url,
        headers=request_headers,
        method=method,
    )
    opener = urllib.request.build_opener(NoRedirectHandler())
    try:
        response = opener.open(request_obj, timeout=timeout)
        with response:
            if method == "HEAD":
                return int(response.status), response.headers, b""
            try:
                body = read_limited(response)
            except Exception as exc:
                raise HealthRequestError(_health_error_category(exc, "response read"), "response read", exc) from exc
            return int(response.status), response.headers, body
    except urllib.error.HTTPError as exc:
        if method == "HEAD":
            return int(exc.code), exc.headers, b""
        try:
            body = read_limited(exc)
        except Exception:
            body = b""
        return int(exc.code), exc.headers, body
    except HealthRequestError:
        raise
    except Exception as exc:
        raise HealthRequestError(_health_error_category(exc, "connection/TLS setup"), "connection/TLS setup", exc) from exc
