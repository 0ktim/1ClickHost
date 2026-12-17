"""Provider-pinned SSH host key management."""
import base64
import hashlib
import os
import re
import subprocess
import stat
import threading
from pathlib import Path
from typing import Any
from oneclickhost.constants import PROVIDER_LABELS, PROVIDER_METADATA
from oneclickhost.paths import DATA_DIR, SSH_CONFIG_PATH, SSH_DATA_DIR, SSH_KNOWN_HOSTS_PATH
from oneclickhost.security.redaction import redact_diagnostic_text

class SSHHostKeyStore:
    """App-scoped known_hosts store pinned to provider-published fingerprints."""
    _lock = threading.RLock()

    @staticmethod
    def _fingerprint(key_blob: str) -> str:
        digest = hashlib.sha256(base64.b64decode(key_blob.encode("ascii"), validate=True)).digest()
        return "SHA256:" + base64.b64encode(digest).decode("ascii").rstrip("=")

    @classmethod
    def _matching_lines(cls, provider_id: str, text: str, port: int | None = None) -> list[str]:
        metadata = PROVIDER_METADATA[provider_id]
        host, port = str(metadata["host"]), int(port or metadata["port"])
        host_token = host if port == 22 else f"[{host}]:{port}"
        accepted = set(metadata.get("fingerprints", ()))
        result: list[str] = []
        for raw in text.splitlines():
            parts = raw.split()
            if len(parts) < 3 or parts[0] != host_token:
                continue
            try:
                if cls._fingerprint(parts[2]) in accepted:
                    result.append(f"{host_token} {parts[1]} {parts[2]}")
            except (ValueError, base64.binascii.Error):
                continue
        return result

    @staticmethod
    def _keyscan_error_detail(stderr: str, host: str, port: int) -> str:
        safe_stderr = redact_diagnostic_text(stderr).strip()[:300]
        lower = safe_stderr.casefold()
        destination = f"{host}:{port}"
        if any(term in lower for term in ("getaddrinfo", "no such host", "could not resolve", "name or service not known")):
            return f"SSH host key DNS resolution failed for {destination}: {safe_stderr or 'name lookup failed'}."
        if any(term in lower for term in ("timed out", "timeout", "operation timed out")):
            return f"SSH host key connection timeout to {destination}: {safe_stderr or 'no key response before timeout'}."
        if any(term in lower for term in ("connection refused", "connection reset", "network is unreachable", "no route to host")):
            return f"SSH host key connection failed for {destination}: {safe_stderr or 'connection was rejected'}."
        if safe_stderr:
            return f"SSH host key scan failed for {destination}: {safe_stderr}."
        return f"SSH host key scan returned no keys from {destination} (exit code did not indicate success)."

    @classmethod
    def ensure_pinned_host(
        cls, provider_id: str, executable: Path, timeout: float = 10.0, port: int | None = None,
    ) -> str:
        metadata = PROVIDER_METADATA[provider_id]
        port = int(port or metadata["port"])
        if port not in tuple(metadata.get("ports", (metadata["port"],))):
            raise RuntimeError(f"SSH port {port} is not documented for {PROVIDER_LABELS[provider_id]}.")
        with cls._lock:
            for directory in (DATA_DIR, SSH_DATA_DIR):
                if os.path.lexists(directory):
                    info = directory.lstat()
                    attrs = getattr(info, "st_file_attributes", 0)
                    reparse = getattr(stat, "FILE_ATTRIBUTE_REPARSE_POINT", 0x400)
                    if directory.is_symlink() or attrs & reparse or not directory.is_dir():
                        raise RuntimeError("The app-managed SSH data directory is not a regular local directory.")
            SSH_DATA_DIR.mkdir(parents=True, exist_ok=True)
            for path in (SSH_CONFIG_PATH, SSH_KNOWN_HOSTS_PATH):
                if os.path.lexists(path):
                    info = path.lstat()
                    attrs = getattr(info, "st_file_attributes", 0)
                    reparse = getattr(stat, "FILE_ATTRIBUTE_REPARSE_POINT", 0x400)
                    if path.is_symlink() or attrs & reparse or not path.is_file() or getattr(info, "st_nlink", 1) > 1:
                        raise RuntimeError(f"The app-managed SSH file {path.name} is not a safe regular file.")
            SSH_CONFIG_PATH.write_text(
                "Host *\n"
                f"  UserKnownHostsFile \"{str(SSH_KNOWN_HOSTS_PATH).replace(chr(92), '/')}\"\n"
                "  GlobalKnownHostsFile none\n"
                "  StrictHostKeyChecking yes\n"
                "  UpdateHostKeys no\n"
                "  BatchMode yes\n"
                "  IdentitiesOnly yes\n"
                "  IdentityFile none\n"
                "  IdentityAgent none\n"
                "  PubkeyAuthentication no\n"
                "  PasswordAuthentication no\n"
                "  KbdInteractiveAuthentication no\n"
                "  ForwardAgent no\n"
                "  ForwardX11 no\n"
                "  PermitLocalCommand no\n"
                "  ProxyCommand none\n"
                "  ProxyJump none\n"
                "  ConnectTimeout 15\n"
                "  ServerAliveInterval 30\n"
                "  ServerAliveCountMax 3\n",
                encoding="utf-8",
            )
            current = SSH_KNOWN_HOSTS_PATH.read_text(encoding="utf-8", errors="replace") if SSH_KNOWN_HOSTS_PATH.is_file() else ""
            existing: list[str] = []
            host = str(metadata["host"])
            host_token = host if port == 22 else f"[{host}]:{port}"
            for line in current.splitlines():
                pieces = line.split()
                if len(pieces) >= 3 and pieces[0] == host_token:
                    existing.append(line)
            if existing:
                pinned = cls._matching_lines(provider_id, "\n".join(existing), port)
                if not pinned or len(pinned) != len(existing):
                    raise RuntimeError(f"SSH host key changed or does not match the official {PROVIDER_LABELS[provider_id]} fingerprint; connection was refused.")
                return host_token

            configured_keys = metadata.get("known_host_keys", {}).get(port, ())
            if configured_keys:
                configured_lines = "\n".join(f"{host_token} {key}" for key in configured_keys)
                pinned = cls._matching_lines(provider_id, configured_lines, port)
                if len(pinned) != len(tuple(configured_keys)):
                    raise RuntimeError(
                        f"The embedded {PROVIDER_LABELS[provider_id]} SSH key does not match its published fingerprint; connection was refused."
                    )
                new_content = current.rstrip() + ("\n" if current.strip() else "") + "\n".join(pinned) + "\n"
                temporary = SSH_KNOWN_HOSTS_PATH.with_suffix(".tmp")
                if os.path.lexists(temporary):
                    info = temporary.lstat()
                    attrs = getattr(info, "st_file_attributes", 0)
                    reparse = getattr(stat, "FILE_ATTRIBUTE_REPARSE_POINT", 0x400)
                    if temporary.is_symlink() or attrs & reparse or not temporary.is_file() or getattr(info, "st_nlink", 1) > 1:
                        raise RuntimeError("The temporary app-managed SSH key file is not a safe regular file.")
                temporary.write_text(new_content, encoding="ascii", newline="\n")
                os.replace(temporary, SSH_KNOWN_HOSTS_PATH)
                return host_token

            keyscan = executable.with_name("ssh-keyscan.exe")
            key_types = ",".join(str(item) for item in metadata.get("host_key_types", ("ed25519", "rsa")))
            try:
                scanned = subprocess.run(
                    [str(keyscan), "-T", str(max(2, int(timeout))), "-p", str(port), "-t", key_types, host],
                    capture_output=True, text=True, timeout=timeout + 2, check=False,
                    creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0),
                )
            except (OSError, subprocess.SubprocessError) as exc:
                raise RuntimeError(f"Could not verify the {PROVIDER_LABELS[provider_id]} SSH host key ({type(exc).__name__}: {redact_diagnostic_text(str(exc))}).") from exc
            pinned = cls._matching_lines(provider_id, scanned.stdout or "", port)
            if not pinned:
                if not (scanned.stdout or "").strip():
                    raise RuntimeError(cls._keyscan_error_detail(scanned.stderr or "", host, port))
                raise RuntimeError(
                    f"The SSH host key from {host}:{port} did not match the provider's published fingerprint; connection was refused."
                )
            new_content = current.rstrip() + ("\n" if current.strip() else "") + "\n".join(pinned) + "\n"
            temporary = SSH_KNOWN_HOSTS_PATH.with_suffix(".tmp")
            temporary.write_text(new_content, encoding="ascii", newline="\n")
            os.replace(temporary, SSH_KNOWN_HOSTS_PATH)
            return host_token
