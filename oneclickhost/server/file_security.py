"""Handle-based static-file validation and Windows reparse-point checks."""
import ctypes
import os
import re
import urllib.parse
from pathlib import Path, PureWindowsPath
from typing import Any
from oneclickhost.core.utils import inside_path
from oneclickhost.paths import APP_DIR, BIN_DIR, DATA_DIR, LOG_DIR

class SecurityManager:
    BLOCKED_NAMES = {
        ".env", ".env.local", ".env.production", ".git", ".svn", ".hg", ".ssh",
        ".htpasswd", ".npmrc", ".pypirc", ".netrc", "id_rsa", "id_ed25519",
        "known_hosts", "credentials", "credentials.json", "secrets.json", "passwords.txt",
        "private.key", "private.pem", "settings.json", "sites.json",
    }
    BLOCKED_SUFFIXES = {
        ".key", ".pem", ".p12", ".pfx", ".p7b", ".p7c", ".jks", ".keystore",
        ".bak", ".backup", ".old", ".orig", ".swp", ".swo", ".dump", ".sql",
        ".zip", ".7z", ".rar", ".tar", ".gz", ".tgz", ".bz2",
    }
    BLOCKED_PARTS = {".git", ".svn", ".hg", ".ssh", "__pycache__", ".venv"}
    SECRET_WORDS = ("password", "passwd", "secret", "private_key", "credentials")
    WINDOWS_RESERVED_NAMES = {
        "CON", "PRN", "AUX", "NUL",
        *(f"COM{number}" for number in range(1, 10)),
        *(f"LPT{number}" for number in range(1, 10)),
    }

    @staticmethod
    def validate_site_root(folder: str | Path) -> Path:
        try:
            root = Path(folder).expanduser().resolve(strict=True)
        except (OSError, RuntimeError) as exc:
            raise ValueError("The selected folder is unavailable.") from exc
        if not root.is_dir():
            raise ValueError("Choose a folder.")
        if root == Path(root.anchor):
            raise ValueError("A whole drive cannot be published.")
        windows_dir = Path(os.environ.get("WINDIR", r"C:\Windows"))
        protected = [windows_dir]
        for key in ("ProgramFiles", "ProgramFiles(x86)", "ProgramW6432"):
            if os.environ.get(key):
                protected.append(Path(os.environ[key]))
        for path in protected:
            try:
                if root == path.resolve():
                    raise ValueError("This is a protected Windows system folder.")
            except OSError:
                continue
        valid_index = False
        for name in ("index.html", "index.htm"):
            try:
                index_file = SecurityManager.resolve_public_file(root, name)
                if index_file.is_file():
                    valid_index = True
                    break
            except (FileNotFoundError, PermissionError):
                pass
        if not valid_index:
            raise ValueError("The folder must contain index.html or index.htm.")
        return root

    @classmethod
    def resolve_public_file(cls, root: Path, relative_path: str) -> Path:
        raw_value = str(relative_path)
        if "\x00" in raw_value or len(raw_value) > 2048:
            raise PermissionError("Invalid path.")
        decoded = raw_value
        for _ in range(5):
            try:
                newer = urllib.parse.unquote(decoded, errors="strict")
            except UnicodeDecodeError as exc:
                raise PermissionError("Invalid URL encoding.") from exc
            if newer == decoded:
                break
            decoded = newer
        else:
            raise PermissionError("Over-encoded paths are not allowed.")
        raw = decoded.replace("\\", "/")
        if raw.startswith("/") or PureWindowsPath(raw).is_absolute() or re.match(r"^[a-zA-Z]:", raw):
            raise PermissionError("Absolute paths are not allowed.")
        parts = [part for part in raw.split("/") if part not in ("", ".")]
        if any(part == ".." for part in parts):
            raise PermissionError("Path traversal is not allowed.")
        for part in parts:
            normalized = part.rstrip(" .")
            lower = normalized.casefold()
            if not normalized or ":" in part or part.endswith((".", " ")) or "~" in part:
                raise PermissionError("Windows-special path names are not served.")
            if normalized.split(".", 1)[0].upper() in cls.WINDOWS_RESERVED_NAMES:
                raise PermissionError("Reserved Windows device names are not served.")
            if lower in cls.BLOCKED_PARTS or lower in cls.BLOCKED_NAMES:
                raise PermissionError("This file is protected.")
            if lower.startswith(".") and lower != ".well-known":
                raise PermissionError("Hidden files are protected.")
            if Path(lower).suffix == ".env":
                raise PermissionError("Environment files are protected.")
            if any(word in lower for word in cls.SECRET_WORDS):
                raise PermissionError("This file may contain credentials.")
            if Path(lower).suffix in cls.BLOCKED_SUFFIXES:
                raise PermissionError("Backup, credential, and archive files are blocked.")
        candidate = root.joinpath(*parts)
        try:
            resolved = candidate.resolve(strict=True)
        except (OSError, RuntimeError):
            raise FileNotFoundError("File not found.")
        if not inside_path(resolved, root):
            raise PermissionError("The path points outside the selected folder.")
        if not resolved.is_file() and not resolved.is_dir():
            raise FileNotFoundError("File not found.")
        cls._check_reparse_points(root, candidate, resolved)
        app_root = APP_DIR.resolve()
        if inside_path(app_root, root) and inside_path(resolved, app_root):
            app_sensitive = {DATA_DIR.resolve(), LOG_DIR.resolve(), BIN_DIR.resolve(), APP_DIR / ".venv"}
            if any(inside_path(resolved, sensitive.resolve()) for sensitive in app_sensitive):
                raise PermissionError("Application data cannot be published.")
            if resolved.name.casefold() in {"1clickhost.py", "start.bat", "requirements.txt"}:
                raise PermissionError("Application files cannot be published.")
        return resolved

    @classmethod
    def open_public_file(cls, root: Path, relative_path: str) -> tuple[Path, Any]:
        """Open and validate one file handle so serving does not reopen a checked path."""
        target = cls.resolve_public_file(root, relative_path)
        cls._check_reparse_points(root, root / target.relative_to(root), target)
        handle = target.open("rb")
        try:
            file_info = os.fstat(handle.fileno())
            stat = stat_module()
            if not stat.S_ISREG(file_info.st_mode) or not inside_path(target.resolve(strict=True), root):
                raise PermissionError("The file changed while it was being opened.")
            if getattr(file_info, "st_nlink", 1) > 1:
                raise PermissionError("Files with multiple hard links are not served.")
            attributes = getattr(file_info, "st_file_attributes", 0)
            reparse_flag = getattr(stat_module(), "FILE_ATTRIBUTE_REPARSE_POINT", 0x400)
            if attributes & reparse_flag:
                raise PermissionError("Reparse-point files are not served.")
            final_path = cls._final_handle_path(handle)
            if final_path is not None:
                final = Path(final_path)
                if not inside_path(final, root):
                    raise PermissionError("The opened file is outside the selected folder.")
                cls.resolve_public_file(root, final.relative_to(root).as_posix())
            # Check the directory chain again after the open. If a parent changed
            # during validation, final handle containment above remains authoritative.
            cls._check_reparse_points(root, root / target.relative_to(root), target)
            return target, handle
        except BaseException:
            handle.close()
            raise

    @staticmethod
    def _final_handle_path(handle: Any) -> str | None:
        if os.name != "nt":
            try:
                proc_path = Path(f"/proc/self/fd/{handle.fileno()}")
                return str(proc_path.resolve(strict=True))
            except OSError:
                return None
        kernel32 = ctypes.WinDLL("kernel32", use_last_error=True)
        get_name = kernel32.GetFinalPathNameByHandleW
        get_name.argtypes = [ctypes.c_void_p, ctypes.c_wchar_p, ctypes.c_uint32, ctypes.c_uint32]
        get_name.restype = ctypes.c_uint32
        import msvcrt
        os_handle = ctypes.c_void_p(msvcrt.get_osfhandle(handle.fileno()))
        size = get_name(os_handle, None, 0, 0)
        if not size:
            raise OSError(ctypes.get_last_error(), "Could not validate the opened file handle.")
        buffer = ctypes.create_unicode_buffer(size + 1)
        written = get_name(os_handle, buffer, len(buffer), 0)
        if not written or written >= len(buffer):
            raise OSError(ctypes.get_last_error(), "Could not validate the opened file handle.")
        value = buffer.value
        if value.startswith("\\\\?\\UNC\\"):
            value = "\\\\" + value[8:]
        elif value.startswith("\\\\?\\"):
            value = value[4:]
        return value

    @staticmethod
    def _check_reparse_points(root: Path, candidate: Path, resolved: Path) -> None:
        current = root
        try:
            relative = candidate.relative_to(root)
        except ValueError:
            raise PermissionError("Path escapes the selected folder.")
        for part in relative.parts:
            current = current / part
            try:
                info = current.lstat()
            except OSError:
                raise FileNotFoundError("File not found.")
            attributes = getattr(info, "st_file_attributes", 0)
            is_reparse = bool(attributes & getattr(stat_module(), "FILE_ATTRIBUTE_REPARSE_POINT", 0x400))
            if current.is_symlink() or is_reparse:
                raise PermissionError("Symbolic links and reparse points are not served.")
        if not inside_path(resolved, root):
            raise PermissionError("Path escapes the selected folder.")

def stat_module() -> Any:
    import stat
    return stat
