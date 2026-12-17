"""Prepare the local 1ClickHost environment and launch the desktop app."""
from __future__ import annotations

import argparse
import hashlib
import os
import subprocess
import sys
import time
import venv
from contextlib import contextmanager
from datetime import datetime
from pathlib import Path


ROOT = Path(__file__).resolve().parent
VENV_DIR = ROOT / ".venv"
REQUIREMENTS = ROOT / "requirements.txt"
APP_FILE = ROOT / "main.py"
FINGERPRINT = VENV_DIR / ".1clickhost-requirements.sha256"
IMPORT_CHECK = "import customtkinter, flask, waitress, PIL, pystray"
BOOTSTRAP_LOCK = ROOT / ".1clickhost-bootstrap.lock"


class BootstrapError(RuntimeError):
    pass


def requirements_digest(path: Path | None = None) -> str:
    selected = path or REQUIREMENTS
    return hashlib.sha256(selected.read_bytes()).hexdigest()


def candidate_backup_path(venv_dir: Path, now: datetime | None = None) -> Path:
    stamp = (now or datetime.now()).strftime("%Y%m%d-%H%M%S")
    candidate = venv_dir.with_name(f"{venv_dir.name}.broken-{stamp}")
    suffix = 1
    while candidate.exists():
        candidate = venv_dir.with_name(f"{venv_dir.name}.broken-{stamp}-{suffix}")
        suffix += 1
    return candidate


def run(command: list[str], *, capture: bool = False) -> subprocess.CompletedProcess[str]:
    try:
        return subprocess.run(
            command, cwd=ROOT, text=True, check=False,
            stdout=subprocess.PIPE if capture else subprocess.DEVNULL,
            stderr=subprocess.STDOUT if capture else subprocess.DEVNULL,
        )
    except OSError as exc:
        return subprocess.CompletedProcess(command, 127, stdout=str(exc) if capture else None)


def _version_ok(executable: Path) -> bool:
    result = run([str(executable), "-c", "import sys; raise SystemExit(0 if sys.version_info >= (3,11) else 1)"])
    return result.returncode == 0


def _pip_available(executable: Path) -> bool:
    return run([str(executable), "-m", "pip", "--version"]).returncode == 0


def _dependencies_valid(executable: Path) -> bool:
    if run([str(executable), "-c", IMPORT_CHECK]).returncode:
        return False
    return run([str(executable), "-m", "pip", "check"]).returncode == 0


@contextmanager
def bootstrap_lock(timeout: float = 180.0):
    """OS-managed installation lock; the kernel releases it if a process exits."""
    lock_path = ROOT / ".1clickhost-bootstrap.lock"
    lock_path.parent.mkdir(parents=True, exist_ok=True)
    handle = lock_path.open("a+b")
    if handle.seek(0, os.SEEK_END) == 0:
        handle.write(b"\0")
        handle.flush()
    handle.seek(0)
    acquired = False
    deadline = time.monotonic() + max(0.0, timeout)
    next_notice = time.monotonic()
    try:
        while not acquired:
            try:
                if os.name == "nt":
                    import msvcrt
                    handle.seek(0)
                    msvcrt.locking(handle.fileno(), msvcrt.LK_NBLCK, 1)
                else:
                    import fcntl
                    fcntl.flock(handle.fileno(), fcntl.LOCK_EX | fcntl.LOCK_NB)
                acquired = True
            except (OSError, BlockingIOError):
                if time.monotonic() >= deadline:
                    raise BootstrapError("Another 1ClickHost setup process is still preparing .venv. Wait for it to finish and start again.")
                if time.monotonic() >= next_notice:
                    print("Waiting for another 1ClickHost setup process to finish…", flush=True)
                    next_notice = time.monotonic() + 5.0
                time.sleep(0.2)
        yield
    finally:
        if acquired:
            try:
                if os.name == "nt":
                    import msvcrt
                    handle.seek(0)
                    msvcrt.locking(handle.fileno(), msvcrt.LK_UNLCK, 1)
                else:
                    import fcntl
                    fcntl.flock(handle.fileno(), fcntl.LOCK_UN)
            except OSError:
                pass
        handle.close()


def prepare_environment() -> Path:
    with bootstrap_lock():
        return _prepare_environment_locked()


def _prepare_environment_locked() -> Path:
    if sys.version_info < (3, 11):
        raise BootstrapError("Python 3.11 or newer is required. Install it from python.org and start again.")
    if not REQUIREMENTS.is_file() or not APP_FILE.is_file() or not (ROOT / "oneclickhost" / "__init__.py").is_file():
        raise BootstrapError("The project files are incomplete: main.py, oneclickhost/, or requirements.txt is missing.")

    base_python = Path(sys.executable).resolve()
    if not _pip_available(base_python):
        raise BootstrapError("The selected Python installation has no pip module. Repair Python and try again.")

    venv_python = VENV_DIR / "Scripts" / "python.exe"
    usable_interpreter = venv_python.is_file() and _version_ok(venv_python) and _pip_available(venv_python)
    if VENV_DIR.exists() and not usable_interpreter:
        backup = candidate_backup_path(VENV_DIR)
        try:
            VENV_DIR.rename(backup)
        except OSError as exc:
            raise BootstrapError(
                f"The existing .venv is damaged and could not be preserved as {backup.name}: {exc}"
            ) from exc

    if not usable_interpreter:
        try:
            venv.EnvBuilder(with_pip=True, clear=False).create(VENV_DIR)
        except (OSError, subprocess.SubprocessError) as exc:
            raise BootstrapError(f"Could not create the local .venv using {base_python.name}: {exc}") from exc
        venv_python = VENV_DIR / "Scripts" / "python.exe"
        if not _version_ok(venv_python) or not _pip_available(venv_python):
            raise BootstrapError("The new .venv could not start Python and pip successfully.")

    digest = requirements_digest()
    saved_digest = FINGERPRINT.read_text(encoding="ascii").strip() if FINGERPRINT.is_file() else ""
    if saved_digest == digest and _dependencies_valid(venv_python):
        return venv_python

    # First check installed packages without a network. A valid offline environment
    # can be adopted and fingerprinted without downloading or reinstalling anything.
    offline = run([str(venv_python), "-m", "pip", "install", "--disable-pip-version-check", "--no-index", "-r", str(REQUIREMENTS)], capture=True)
    if offline.returncode != 0:
        install = run([
            str(venv_python), "-m", "pip", "install", "--disable-pip-version-check",
            "-r", str(REQUIREMENTS),
        ], capture=True)
        if install.returncode != 0:
            tail = (install.stdout or "").strip()[-900:]
            raise BootstrapError(
                "Dependency installation failed. Check the internet connection and requirements.txt.\n" + tail
            )

    if not _dependencies_valid(venv_python):
        raise BootstrapError("Some Python libraries are missing or incompatible. See the pip output and try again.")

    VENV_DIR.mkdir(parents=True, exist_ok=True)
    temporary = FINGERPRINT.with_suffix(".tmp")
    temporary.write_text(digest + "\n", encoding="ascii")
    os.replace(temporary, FINGERPRINT)
    return venv_python


def launch(executable: Path, *, debug: bool = False) -> None:
    gui_interpreter = executable if debug else executable.with_name("pythonw.exe")
    if not gui_interpreter.is_file():
        expected = "python.exe" if debug else "pythonw.exe"
        raise BootstrapError(f"{expected} is missing from the selected Python environment.")
    try:
        command = [str(gui_interpreter), str(APP_FILE)]
        subprocess.Popen(command, cwd=ROOT, close_fds=True)
    except OSError as exc:
        raise BootstrapError(f"Could not start 1ClickHost: {exc}") from exc


def main() -> int:
    parser = argparse.ArgumentParser()
    parser.add_argument("--no-launch", action="store_true", help="prepare the environment without opening the UI")
    parser.add_argument("--debug", action="store_true", help="keep the Python console visible for startup diagnostics")
    args = parser.parse_args()
    try:
        executable = prepare_environment()
        if not args.no_launch:
            launch(executable, debug=args.debug)
    except (BootstrapError, OSError) as exc:
        print(f"1ClickHost could not start.\n\n{exc}")
        return 1
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
