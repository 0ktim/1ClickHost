"""Conditional and single-byte-range handling for validated file responses."""
from __future__ import annotations

from typing import Any

from werkzeug.exceptions import RequestedRangeNotSatisfiable
from werkzeug.wrappers import Response


def unsatisfiable_range_response(size: int) -> Response:
    """Build the standard empty 416 response for an unsatisfiable byte range."""
    return Response(
        status=416,
        headers={
            "Accept-Ranges": "bytes",
            "Content-Range": f"bytes */{max(0, int(size))}",
            "Content-Length": "0",
        },
    )


def apply_file_conditionals(
    response: Response,
    file_handle: Any,
    *,
    method: str,
    range_header: str,
    environ: dict[str, Any],
    size: int,
) -> Response:
    """Apply ETag/date/range rules while retaining the secure open file handle.

    The established behavior is preserved: HEAD and unsupported or multiple
    ranges are served as a normal full response; one supported byte range uses
    Werkzeug's standard conditional handling and returns 416 when unsatisfied.
    """
    range_unit, separator, range_value = range_header.partition("=")
    ignore_range = bool(range_header) and (
        method == "HEAD"
        or not separator
        or range_unit.strip().casefold() != "bytes"
        or "," in range_value
    )
    conditional_environ = environ.copy()
    if ignore_range:
        conditional_environ.pop("HTTP_RANGE", None)
    elif size == 0 and range_header and response._is_range_request_processable(conditional_environ):
        response.close()
        file_handle.close()
        return unsatisfiable_range_response(size)

    try:
        response.make_conditional(
            conditional_environ,
            accept_ranges=True,
            complete_length=size,
        )
    except RequestedRangeNotSatisfiable:
        response.close()
        file_handle.close()
        return unsatisfiable_range_response(size)
    return response
