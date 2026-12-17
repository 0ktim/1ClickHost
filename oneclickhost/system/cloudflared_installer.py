"""Secure Cloudflared acquisition, verification, and replacement."""
import json
import os
import platform
import re
import shutil
import subprocess
import sys
import threading
import urllib.parse
import urllib.request
import uuid
from pathlib import Path
from typing import Callable
from oneclickhost.paths import APP_DIR, BIN_DIR, CLOUDFLARED_PATH
from oneclickhost.version import APP_NAME, APP_USER_AGENT_VERSION
from oneclickhost.providers.cloudflare import CloudflareTunnelManager
from oneclickhost.security.checksum import ChecksumError, verify_sha256

class CloudflaredInstaller:
    API_URL = "https://api.github.com/repos/cloudflare/cloudflared/releases/latest"
    URLS = {
        "amd64": "https://github.com/cloudflare/cloudflared/releases/latest/download/cloudflared-windows-amd64.exe",
        "386": "https://github.com/cloudflare/cloudflared/releases/latest/download/cloudflared-windows-386.exe",
    }
    _lock = threading.RLock()

    @classmethod
    def architecture(cls) -> str:
        machine = platform.machine().casefold()
        if machine in ("amd64", "x86_64", "x64") or sys.maxsize > 2**32 and machine not in ("i386", "i686", "x86"):
            return "amd64"
        if machine in ("x86", "i386", "i686") or sys.maxsize <= 2**32:
            return "386"
        raise RuntimeError(f"Windows architecture {machine or 'unknown'} is not supported by Cloudflared.")

    @classmethod
    def get_latest_info(cls, timeout: float = 15.0) -> dict[str, str]:
        request_obj = urllib.request.Request(
            cls.API_URL,
            headers={"User-Agent": f"{APP_NAME}/{APP_USER_AGENT_VERSION}", "Accept": "application/vnd.github+json"},
        )
        with urllib.request.urlopen(request_obj, timeout=timeout) as response:
            payload = json.loads(response.read(2 * 1024 * 1024).decode("utf-8"))
        if not isinstance(payload, dict):
            raise RuntimeError("The official Cloudflare release metadata was not a JSON object.")
        tag = str(payload.get("tag_name", "")).strip()
        if not re.fullmatch(r"[A-Za-z0-9][A-Za-z0-9._-]{0,79}", tag):
            raise RuntimeError("The official Cloudflare release did not contain a valid release tag.")
        asset = "cloudflared-windows-" + cls.architecture() + ".exe"
        candidates = [item for item in payload.get("assets", ())
                      if isinstance(item, dict) and item.get("name") == asset]
        if len(candidates) != 1:
            raise RuntimeError(f"The official Cloudflare release must contain exactly one {asset} asset.")
        asset_info = candidates[0]
        if asset_info.get("state", "uploaded") != "uploaded":
            raise RuntimeError("The official Cloudflare executable asset is not fully uploaded.")
        download_url = str(asset_info.get("browser_download_url", ""))
        expected_path = f"/cloudflare/cloudflared/releases/download/{tag}/{asset}"
        parsed_url = urllib.parse.urlsplit(download_url)
        if (parsed_url.scheme != "https" or parsed_url.hostname != "github.com"
                or parsed_url.port is not None or parsed_url.username or parsed_url.password
                or parsed_url.path != expected_path or parsed_url.query or parsed_url.fragment):
            raise RuntimeError("The official Cloudflare release contains an unexpected executable URL.")

        api_digest = asset_info.get("digest")
        checksum = ""
        if api_digest:
            # GitHub's release asset API represents this field as sha256:<hex>.
            checksum = str(api_digest)
            if not re.fullmatch(r"sha256:[0-9a-fA-F]{64}", checksum):
                raise RuntimeError("The official Cloudflare asset digest has an invalid format.")

        release_body = str(payload.get("body", ""))
        patterns = (
            rf"\b{re.escape(asset)}\s*:\s*([a-fA-F0-9]{{64}})\b",
            rf"\b([a-fA-F0-9]{{64}})\s+\*?{re.escape(asset)}\b",
        )
        body_checksum = ""
        for pattern in patterns:
            match = re.search(pattern, release_body, flags=re.IGNORECASE)
            if match:
                body_checksum = match.group(1).lower()
                break
        if checksum and body_checksum and checksum.split(":", 1)[1].casefold() != body_checksum:
            raise RuntimeError("The Cloudflare release metadata and published checksum list disagree.")
        checksum = checksum or body_checksum
        if not checksum:
            raise ChecksumError("The official Cloudflare release did not publish a SHA-256 checksum for this asset.")
        # Normalize here so malformed metadata is rejected before any download.
        from oneclickhost.security.checksum import normalize_sha256
        checksum = normalize_sha256(checksum)
        return {"version": tag, "checksum": checksum, "asset": asset, "download_url": download_url}

    @classmethod
    def verify_binary(cls, path: Path, timeout: float = 12.0) -> str:
        flags = getattr(subprocess, "CREATE_NO_WINDOW", 0)
        try:
            result = subprocess.run(
                [str(path), "--version"], cwd=str(APP_DIR),
                env=CloudflareTunnelManager.isolated_environment(),
                capture_output=True, text=True, encoding="utf-8", errors="replace",
                timeout=timeout, check=False, creationflags=flags,
            )
        except (OSError, subprocess.TimeoutExpired) as exc:
            raise RuntimeError(f"Cloudflared did not pass its version check: {exc}") from exc
        output = (result.stdout + "\n" + result.stderr).strip()
        if result.returncode != 0 or "cloudflared" not in output.casefold():
            raise RuntimeError("The downloaded Cloudflared executable failed its version check.")
        match = re.search(r"version\s+([^\s]+)", output, re.IGNORECASE)
        return match.group(1) if match else output[:100]

    @classmethod
    def ensure(cls, progress: Callable[[int, str], None] | None = None, force: bool = False) -> tuple[Path, str]:
        executable = CLOUDFLARED_PATH
        with cls._lock:
            if executable.exists() and not force:
                version = cls.verify_binary(executable)
                return executable, version
            arch = cls.architecture()
            if progress:
                progress(1, "Checking the official Cloudflare release…")
            info = cls.get_latest_info(timeout=15)
            if info.get("asset") != "cloudflared-windows-" + arch + ".exe":
                raise RuntimeError("The Cloudflare release metadata selected an unexpected architecture.")
            expected = info.get("checksum")
            if not expected:
                raise ChecksumError("The official Cloudflare release did not provide a SHA-256 checksum.")
            url = info.get("download_url", "")
            temp_path = BIN_DIR / ("cloudflared-" + uuid.uuid4().hex + ".exe")
            request_obj = urllib.request.Request(url, headers={"User-Agent": f"{APP_NAME}/{APP_USER_AGENT_VERSION}"})
            try:
                BIN_DIR.mkdir(parents=True, exist_ok=True)
                with urllib.request.urlopen(request_obj, timeout=30) as response, temp_path.open("wb") as output:
                    total = int(response.headers.get("Content-Length", "0") or "0")
                    if total > 150 * 1024 * 1024:
                        raise RuntimeError("The Cloudflared download is larger than the allowed size.")
                    downloaded = 0
                    while True:
                        chunk = response.read(1024 * 1024)
                        if not chunk:
                            break
                        output.write(chunk)
                        downloaded += len(chunk)
                        if downloaded > 150 * 1024 * 1024:
                            raise RuntimeError("The Cloudflared download is larger than the allowed size.")
                        if progress:
                            percent = min(95, int(downloaded * 95 / total)) if total else 0
                            progress(percent, f"Downloading Cloudflared ({downloaded // (1024 * 1024)} MB)…")
                    output.flush()
                    os.fsync(output.fileno())
                if total and downloaded != total:
                    raise RuntimeError("The Cloudflared download was incomplete according to Content-Length.")
                if downloaded == 0:
                    raise RuntimeError("The Cloudflared download was empty.")
                verify_sha256(temp_path, expected)
                if progress:
                    progress(96, "Verifying the Cloudflared executable…")
                version = cls.verify_binary(temp_path)
                os.replace(temp_path, executable)
                if progress:
                    progress(100, f"Cloudflared {version} is ready.")
                return executable, version
            except Exception:
                try:
                    temp_path.unlink(missing_ok=True)
                except OSError:
                    pass
                raise
