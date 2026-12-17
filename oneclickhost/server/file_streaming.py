"""Resource-safe byte counting for validated file response streams."""
from __future__ import annotations

from typing import Any, Callable


def install_streaming_body(
    response: Any,
    file_handle: Any,
    *,
    count_bytes: Callable[[int], None] | None = None,
    track_bytes: bool = True,
) -> Any:
    """Wrap an existing Werkzeug file iterable and close both owned resources."""
    body = response.response

    def counted_body():
        try:
            for chunk in body:
                if track_bytes and count_bytes is not None:
                    count_bytes(len(chunk))
                yield chunk
        finally:
            close_body = getattr(body, "close", None)
            if callable(close_body):
                close_body()
            file_handle.close()

    response.response = counted_body()
    response.call_on_close(file_handle.close)
    return response
