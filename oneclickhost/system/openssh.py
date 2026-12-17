"""Detection of the official Windows OpenSSH Client."""
import os
import shutil
import subprocess
import sys
import threading
from dataclasses import dataclass
from pathlib import Path
from typing import Any

@dataclass(frozen=True)
class OpenSSHStatus:
    available: bool
    executable: str = ""
    version: str = ""
    reason: str = ""

class OpenSSHClientManager:
    """Detect only Microsoft's Windows optional-feature OpenSSH client."""
    _cached: OpenSSHStatus | None = None
    _lock = threading.Lock()

    @classmethod
    def candidates(cls) -> list[Path]:
        if os.name != "nt":
            return []
        system_root = Path(os.environ.get("SystemRoot", r"C:\Windows"))
        candidates = [system_root / "System32" / "OpenSSH" / "ssh.exe"]
        if os.environ.get("PROCESSOR_ARCHITEW6432"):
            candidates.insert(0, system_root / "Sysnative" / "OpenSSH" / "ssh.exe")
        return candidates

    @classmethod
    def check(cls, refresh: bool = False) -> OpenSSHStatus:
        with cls._lock:
            if cls._cached is not None and not refresh:
                return cls._cached
            if os.name != "nt":
                cls._cached = OpenSSHStatus(False, reason="SSH tunnel providers require Windows OpenSSH Client.")
                return cls._cached
            for candidate in cls.candidates():
                if not candidate.is_file():
                    continue
                try:
                    result = subprocess.run(
                        [str(candidate), "-V"], capture_output=True, text=True,
                        timeout=5, check=False, creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0),
                    )
                    version_output = (result.stderr or result.stdout or "").strip()
                    if result.returncode not in (0, 1) or "OpenSSH_for_Windows" not in version_output:
                        continue
                    cls._cached = OpenSSHStatus(True, str(candidate), version_output[:160], "")
                    return cls._cached
                except (OSError, subprocess.SubprocessError) as exc:
                    cls._cached = OpenSSHStatus(False, reason=f"System OpenSSH could not be started ({type(exc).__name__}).")
                    return cls._cached
            cls._cached = OpenSSHStatus(False, reason="Windows OpenSSH Client is unavailable; enable the Windows optional feature.")
            return cls._cached
