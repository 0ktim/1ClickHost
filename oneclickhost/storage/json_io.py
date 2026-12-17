"""Atomic and bounded JSON persistence helpers."""
import json
import logging
import os
import shutil
from datetime import datetime
from pathlib import Path
from typing import Any
from oneclickhost.version import APP_NAME

def atomic_json_write(path: Path, data: Any) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    temp_path = path.with_suffix(path.suffix + ".tmp")
    encoded = json.dumps(data, ensure_ascii=False, indent=2)
    with temp_path.open("w", encoding="utf-8", newline="\n") as handle:
        handle.write(encoded)
        handle.flush()
        os.fsync(handle.fileno())
    os.replace(temp_path, path)

def safe_json_read(path: Path, default: Any, backup_corrupt: bool = True) -> Any:
    if not path.exists():
        atomic_json_write(path, default)
        return default
    try:
        with path.open("r", encoding="utf-8") as handle:
            return json.load(handle)
    except (OSError, json.JSONDecodeError, UnicodeDecodeError) as exc:
        if backup_corrupt:
            try:
                stamp = datetime.now().strftime("%Y%m%d-%H%M%S")
                shutil.copy2(path, path.with_name(f"{path.name}.broken-{stamp}"))
            except OSError:
                pass
        logging.getLogger(APP_NAME).error("Could not read %s: %s", path.name, exc)
        atomic_json_write(path, default)
        return default
