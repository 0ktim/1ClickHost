"""Loopback-only Flask/Waitress static website server."""
import hashlib
import mimetypes
import os
import secrets
import socket
import threading
import time
import urllib.parse
from pathlib import Path
from typing import Any, Callable
from flask import Flask, Response, abort, request, send_file
from waitress import create_server
from oneclickhost.constants import MAX_PUBLIC_HEALTH_BODY, PROBE_HEADER
from oneclickhost.server.file_security import SecurityManager
from oneclickhost.server.file_streaming import install_streaming_body
from oneclickhost.server.http_range import apply_file_conditionals
from oneclickhost.server.statistics import RequestStatistics

class StaticWebServer:
    def __init__(self, site_id: str, root: Path, preferred_port: int, auto_port: bool) -> None:
        self.site_id = site_id
        self.root = root
        self.preferred_port = preferred_port
        self.auto_port = auto_port
        self.port = 0
        self._statistics = RequestStatistics()
        self.serving_gate = threading.Event()
        self._gate_lock = threading.Lock()
        self.serving_gate.set()
        self._server: Any = None
        self._thread: threading.Thread | None = None
        self._started = threading.Event()
        self._error: BaseException | None = None
        self.health_session_id = secrets.token_urlsafe(32)
        self.health_body = secrets.token_urlsafe(32).encode("ascii")
        self.probe_token = secrets.token_urlsafe(32)
        self.index_sha256 = ""
        self.index_size = 0
        self.index_name = ""
        self._index_lock = threading.RLock()
        self.app: Flask | None = self._make_app()

    def refresh_index_fingerprint(self) -> tuple[str, int]:
        """Validate the publishable index handle without reading its contents."""
        for name in ("index.html", "index.htm"):
            index_path = self.root / name
            try:
                index_path.lstat()
            except FileNotFoundError:
                continue
            except OSError as exc:
                raise PermissionError("The site index file is unavailable.") from exc
            _, handle = SecurityManager.open_public_file(self.root, name)
            try:
                size = int(os.fstat(handle.fileno()).st_size)
            finally:
                handle.close()
            with self._index_lock:
                self.index_name = name
                self.index_size = size
                self.index_sha256 = ""
            return "", size
        raise FileNotFoundError("The selected folder does not contain a publishable index.html or index.htm.")

    def _make_app(self) -> Flask:
        app = Flask(f"1clickhost_{self.site_id}", static_folder=None)
        app.config.update(MAX_CONTENT_LENGTH=0, SEND_FILE_MAX_AGE_DEFAULT=0)

        @app.before_request
        def count_requests() -> None:
            is_health_endpoint = request.endpoint == "health_endpoint"
            supplied_probe = request.headers.get(PROBE_HEADER, "")
            is_probe = (
                bool(supplied_probe) and supplied_probe.isascii()
                and secrets.compare_digest(supplied_probe, self.probe_token)
            )
            request.environ["1clickhost.internal_probe"] = bool(is_health_endpoint or is_probe)
            if not self.serving_gate.is_set():
                self._increment_stat("blocked_requests")
                abort(503)
            self._statistics.record_request(internal=bool(is_health_endpoint or is_probe))

        @app.route("/.1clickhost-health/<session_id>", methods=["GET"])
        def health_endpoint(session_id: str) -> Response:
            if not session_id.isascii() or not secrets.compare_digest(session_id, self.health_session_id):
                abort(404)
            return Response(self.health_body, status=200, mimetype="text/plain")

        @app.after_request
        def security_headers(response: Response) -> Response:
            response.headers["X-Content-Type-Options"] = "nosniff"
            response.headers["Referrer-Policy"] = "strict-origin-when-cross-origin"
            response.headers["Permissions-Policy"] = "camera=(), microphone=(), geolocation=()"
            is_internal = bool(request.environ.get("1clickhost.internal_probe"))
            if is_internal and request.endpoint == "health_endpoint":
                response.headers["Cache-Control"] = "no-store, no-cache, must-revalidate, max-age=0"
                response.headers["Pragma"] = "no-cache"
                response.headers["Expires"] = "0"
            elif is_internal:
                response.headers["Cache-Control"] = "no-store, no-cache, must-revalidate, max-age=0"
                response.headers["Pragma"] = "no-cache"
                response.headers["Expires"] = "0"
            else:
                response.headers["Cache-Control"] = "no-cache"
            if response.status_code >= 400 and not is_internal:
                self._increment_stat("failed_requests")
            return response

        @app.route("/", defaults={"relative_path": ""}, methods=["GET", "HEAD"])
        @app.route("/<path:relative_path>", methods=["GET", "HEAD"])
        def serve_static(relative_path: str) -> Response:
            try:
                target = SecurityManager.resolve_public_file(self.root, relative_path)
                if target.is_dir():
                    index_file = None
                    for index_name in ("index.html", "index.htm"):
                        try:
                            index_file = SecurityManager.resolve_public_file(
                                self.root, (relative_path.rstrip("/") + "/" + index_name).lstrip("/")
                            )
                            if index_file.is_file():
                                break
                        except (FileNotFoundError, PermissionError):
                            index_file = None
                    if not index_file or not index_file.is_file():
                        abort(404)
                    target = index_file
                if not target.is_file():
                    abort(404)
                relative = target.relative_to(self.root).as_posix()
                target, handle = SecurityManager.open_public_file(self.root, relative)
                mimetype = mimetypes.guess_type(target.name)[0]
                try:
                    response = send_file(
                        handle, mimetype=mimetype, download_name=target.name,
                        conditional=False, etag=False, max_age=0,
                    )
                    file_info = os.fstat(handle.fileno())
                    size = int(file_info.st_size)
                    identity = (
                        f"{getattr(file_info, 'st_dev', 0):x}:"
                        f"{getattr(file_info, 'st_ino', 0):x}:{size:x}:"
                        f"{getattr(file_info, 'st_mtime_ns', int(file_info.st_mtime * 1_000_000_000)):x}"
                    )
                    response.set_etag(hashlib.sha256(identity.encode("ascii")).hexdigest())
                    response.last_modified = file_info.st_mtime
                    response.content_length = size

                    internal_request = bool(request.environ.get("1clickhost.internal_probe"))
                    request_method = request.method
                    response = apply_file_conditionals(
                        response,
                        handle,
                        method=request_method,
                        range_header=request.headers.get("Range", ""),
                        environ=request.environ,
                        size=size,
                    )
                    if response.status_code == 416:
                        return response
                    return install_streaming_body(
                        response,
                        handle,
                        count_bytes=lambda amount: self._increment_stat("bytes_served", amount),
                        track_bytes=not internal_request and request_method != "HEAD",
                    )
                except BaseException:
                    handle.close()
                    raise
            except PermissionError:
                abort(404)
            except FileNotFoundError:
                abort(404)
            except OSError:
                abort(403)

        @app.errorhandler(404)
        def not_found(_error: Any) -> tuple[str, int]:
            return "Not found", 404

        @app.errorhandler(405)
        def method_not_allowed(_error: Any) -> tuple[str, int]:
            return "Method not allowed", 405

        @app.errorhandler(500)
        def internal_error(_error: Any) -> tuple[str, int]:
            return "Internal server error", 500

        return app

    def _increment_stat(self, name: str, amount: int = 1) -> None:
        self._statistics.increment(name, amount)

    def block_requests(self) -> None:
        with self._gate_lock:
            self.serving_gate.clear()

    def stats(self) -> dict[str, int]:
        return self._statistics.snapshot()

    def start(self, timeout: float = 12.0, cancelled: threading.Event | None = None) -> int:
        def check_cancelled() -> None:
            if cancelled is not None and cancelled.is_set():
                self.stop()
                raise InterruptedError("Publishing was stopped.")

        check_cancelled()
        with self._gate_lock:
            if cancelled is None or not cancelled.is_set():
                self.serving_gate.set()
        if cancelled is not None and cancelled.is_set():
            check_cancelled()
        self.refresh_index_fingerprint()
        check_cancelled()
        listener = socket.socket(socket.AF_INET, socket.SOCK_STREAM)
        try:
            # Keep the OS-selected port reserved by handing the already-bound
            # socket directly to Waitress. This is race-free and has no small
            # retry window or hidden per-app port cap.
            listener.bind(("127.0.0.1", 0 if self.auto_port else self.preferred_port))
            listener.listen(socket.SOMAXCONN)
            listener.setblocking(False)
            self.port = int(listener.getsockname()[1])
            check_cancelled()
            app = self.app if self.app is not None else self._make_app()
            self.app = app
            self._server = create_server(
                app, sockets=[listener], threads=8,
                channel_timeout=30, cleanup_interval=15,
                max_request_header_size=16 * 1024, max_request_body_size=64 * 1024,
            )
            listener = None
            check_cancelled()
        except OSError as exc:
            if listener:
                listener.close()
            if not self.auto_port:
                raise OSError(f"Port {self.preferred_port} is unavailable: {exc}") from exc
            raise OSError(f"The operating system could not allocate a local port: {exc}") from exc
        except BaseException:
            if listener:
                listener.close()
            raise

        def serve_forever() -> None:
            self._started.set()
            try:
                self._server.run()
            except BaseException as exc:
                self._error = exc

        self._thread = threading.Thread(target=serve_forever, name=f"web-{self.site_id[:8]}", daemon=True)
        self._thread.start()
        deadline = time.monotonic() + timeout
        while not self._started.is_set() and time.monotonic() < deadline:
            check_cancelled()
            self._started.wait(min(0.1, max(0.0, deadline - time.monotonic())))
        if not self._started.is_set():
            self.stop()
            raise TimeoutError("The local web server did not start in time.")
        probe_url = f"http://127.0.0.1:{self.port}/.1clickhost-health/{urllib.parse.quote(self.health_session_id, safe='')}?probe={secrets.token_urlsafe(8)}"
        deadline = time.monotonic() + timeout
        while time.monotonic() < deadline:
            check_cancelled()
            if self._error:
                self.stop()
                raise OSError(f"The local web server stopped: {self._error}")
            try:
                req = urllib.request.Request(
                    probe_url,
                    headers={"Cache-Control": "no-store", PROBE_HEADER: self.probe_token},
                )
                with urllib.request.urlopen(req, timeout=1) as response:
                    if response.status == 200 and response.read(MAX_PUBLIC_HEALTH_BODY + 1) == self.health_body:
                        return self.port
            except (urllib.error.URLError, TimeoutError, OSError):
                if cancelled is not None and cancelled.wait(0.08):
                    check_cancelled()
                else:
                    time.sleep(0.08)
        self.stop()
        raise TimeoutError("The local web server did not pass its readiness check.")

    def stop(self) -> None:
        self.block_requests()
        server = self._server
        errors: list[str] = []
        if server is not None:
            # Stop Waitress from accepting new channels, but keep its trigger
            # socket alive while active workers finish and signal the loop.
            if hasattr(server, "accepting"):
                server.accepting = False
            dispatcher = getattr(server, "task_dispatcher", None)
            if dispatcher is not None:
                try:
                    dispatcher.shutdown(timeout=6)
                except Exception as exc:
                    errors.append(f"Waitress worker shutdown failed: {exc}")
                workers = getattr(dispatcher, "threads", None)
                if workers:
                    server_map = getattr(server, "_map", None)
                    trigger = getattr(server, "trigger", None)
                    if server_map is not None:
                        for channel in list(server_map.values()):
                            if channel is server or channel is trigger:
                                continue
                            close_channel = getattr(channel, "close", None)
                            if callable(close_channel):
                                try:
                                    close_channel()
                                except OSError as exc:
                                    errors.append(f"Waitress channel close failed: {exc}")
                    try:
                        dispatcher.shutdown(timeout=3)
                    except Exception as exc:
                        errors.append(f"Waitress worker retry failed: {exc}")
                if getattr(dispatcher, "threads", None):
                    errors.append("Waitress worker threads did not finish within the shutdown deadline.")
            try:
                server.close()
            except (OSError, RuntimeError) as exc:
                errors.append(f"Waitress close failed: {exc}")
            asyncore = getattr(server, "asyncore", None)
            server_map = getattr(server, "_map", None)
            close_all = getattr(asyncore, "close_all", None)
            if server_map is not None and callable(close_all):
                try:
                    # Waitress uses this same close_all path for its multi-socket
                    # server; it releases accepted channels as well as the listener.
                    close_all(server_map)
                except Exception as exc:
                    errors.append(f"Waitress channel shutdown failed: {exc}")
        if self._thread and self._thread.is_alive():
            self._thread.join(timeout=8)
        if self._thread and self._thread.is_alive():
            errors.append("The Waitress server loop did not stop within 8 seconds.")
        if not errors:
            self._server = None
            self._thread = None
            # Flask's registered handlers close over this server instance.
            # Drop that reference cycle after all Waitress workers have stopped
            # so repeated site lifecycles do not retain thread/socket handles
            # until a later cyclic-GC pass. start() rebuilds the app if reused.
            self.app = None
        else:
            raise RuntimeError(" ".join(errors))

    def count(self) -> int:
        return self._statistics.visitor_count

    @property
    def request_count(self) -> int:
        """Compatibility view of the former mutable visitor request counter."""
        return self._statistics.visitor_count
