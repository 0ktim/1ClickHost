"""Streaming SHA-256 verification for downloaded application components."""
import hashlib
import re
from pathlib import Path

class ChecksumError(ValueError):
    """The expected or calculated checksum could not be trusted."""

def normalize_sha256(expected: str | None) -> str:
    if expected is None or not str(expected).strip():
        raise ChecksumError("The official release did not provide a SHA-256 checksum.")
    value=str(expected).strip()
    if value.casefold().startswith("sha256:"): value=value.split(":",1)[1]
    if not re.fullmatch(r"[0-9a-fA-F]{64}",value): raise ChecksumError("The official SHA-256 checksum has an invalid format.")
    return value.casefold()

def sha256_file(path: Path, chunk_size: int = 1024*1024) -> str:
    digest=hashlib.sha256()
    try:
        with Path(path).open("rb") as handle:
            while True:
                chunk=handle.read(max(4096,int(chunk_size)))
                if not chunk: break
                digest.update(chunk)
    except OSError as exc:
        raise ChecksumError(f"Could not read the downloaded file for SHA-256 verification ({type(exc).__name__}).") from exc
    return digest.hexdigest()

def verify_sha256(path: Path, expected: str | None) -> str:
    normalized=normalize_sha256(expected); actual=sha256_file(path)
    if actual != normalized: raise ChecksumError("The downloaded file did not match the official SHA-256 checksum.")
    return actual
