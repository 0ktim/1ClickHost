"""Separate local-only START -> ONLINE -> STOP -> OFFLINE soak test.

Run with the project's Python environment:
    python -m tests.soak_lifecycle --cycles 100

No real Cloudflare tunnels are created; the tunnel and public health route are
controlled test doubles while Waitress and the per-session cleanup are real.
"""

import argparse
import ctypes
import gc
import importlib.util
import os
import socket
import sys
import tempfile
import threading
import time
import tracemalloc
from pathlib import Path
from unittest import mock
import oneclickhost.providers.registry as provider_registry_module


from oneclickhost import compat as APP


class MemoryStore:
    def __init__(self, site):
        self.site = site
        self.lock = threading.RLock()

    def get(self, site_id):
        with self.lock:
            return self.site.copy() if self.site["id"] == site_id else None

    def update(self, site_id, **values):
        with self.lock:
            if self.site["id"] != site_id:
                return None
            self.site.update(values)
            return self.site.copy()


class MemorySettings:
    VALUES = {
        "preferred_port": 8080,
        "auto_port": True,
        "connect_timeout": 15,
        "language": "en",
        "auto_reconnect": True,
        "reconnect_attempts": 1,
    }

    def get(self, key, default=None):
        return self.VALUES.get(key, default)

    def update(self, _values):
        return None


class MemoryLogs:
    def add(self, level, site, source, message):
        return {"level": level, "site": site, "source": source, "message": message}


class SimulatedTunnel:
    provider_id = "cloudflare"

    def __init__(self, _executable, _site_id, callback, _protocol="auto"):
        self.active = False
        self.url = ""
        self._exit_callback = callback

    def start(self, _local_url, _timeout, cancelled):
        if cancelled.is_set():
            raise InterruptedError("test cancelled")
        self.active = True
        self.url = "https://soak-test.trycloudflare.com"
        return self.url

    def set_exit_callback(self, callback):
        self._exit_callback = callback

    def alive(self):
        return self.active

    def wait_for_connection(self, _timeout, cancelled):
        return self.active and not cancelled.is_set(), "Simulated Cloudflare Edge connection ready."

    def get_public_url(self):
        return self.url

    def get_transport_name(self):
        return "QUIC"

    def get_health_probe_headers(self):
        return {}

    def get_limits(self):
        return {}

    def get_exit_reason(self):
        return "Simulated Cloudflare tunnel stopped."

    def stop(self):
        self.active = False


def simulated_installer_ensure(_cls, _progress):
    return Path("test-cloudflared"), "soak"


def simulated_public_health_check(*_args, **_kwargs):
    return True, 0.0, "ok"


def current_process_handle_count() -> int | None:
    if os.name != "nt":
        return None
    try:
        from ctypes import wintypes

        kernel32 = ctypes.WinDLL("kernel32", use_last_error=True)
        get_current_process = kernel32.GetCurrentProcess
        get_current_process.restype = wintypes.HANDLE
        get_handle_count = kernel32.GetProcessHandleCount
        get_handle_count.argtypes = (wintypes.HANDLE, ctypes.POINTER(wintypes.DWORD))
        get_handle_count.restype = wintypes.BOOL
        count = wintypes.DWORD()
        if not get_handle_count(get_current_process(), ctypes.byref(count)):
            return None
        return int(count.value)
    except (AttributeError, OSError, TypeError, ValueError):
        return None


def run(cycles: int | None, duration_seconds: float | None = None) -> None:
    with tempfile.TemporaryDirectory(prefix="1clickhost-soak-") as temporary:
        root = Path(temporary)
        (root / "index.html").write_text("<h1>Local soak fixture</h1>", encoding="utf-8")
        site = {
            "id": "soak-site",
            "name": "Soak fixture",
            "path": str(root),
            "status": "OFFLINE",
            "port": 0,
            "public_url": "",
            "local_url": "",
            "started_at": "",
            "requests": 0,
            "error": "",
            "retry_after_until": "",
        }
        store = MemoryStore(site)
        settings = MemorySettings()
        logs = MemoryLogs()
        tracemalloc.start()
        start_memory = tracemalloc.get_traced_memory()[0]
        peak_memory = start_memory
        start_handles = current_process_handle_count()
        completed_cycles = 0
        started_at = time.monotonic()
        deadline = started_at + duration_seconds if duration_seconds is not None else None
        try:
            with mock.patch.object(
                     APP.CloudflaredInstaller, "ensure",
                     new=classmethod(simulated_installer_ensure),
                 ), \
                 mock.patch.object(provider_registry_module, "CloudflareTunnelManager", new=SimulatedTunnel), \
                 mock.patch.object(
                     APP.SiteSession, "_public_health_check",
                     new=staticmethod(simulated_public_health_check),
                 ):
                while cycles is None or completed_cycles < cycles:
                    if deadline is not None and completed_cycles and time.monotonic() >= deadline:
                        break
                    cycle = completed_cycles + 1
                    store.update("soak-site", status="STARTING", error="", requests=0)
                    generation = cycle
                    store.update("soak-site", _generation=generation)
                    session = APP.SiteSession(
                        "soak-site", store, settings, logs, lambda _event: None,
                        generation=generation,
                        is_current=lambda gen=generation: store.get("soak-site").get("_generation") == gen,
                    )
                    worker = threading.Thread(target=session.run, name=f"soak-owner-{cycle}")
                    worker.start()
                    online_deadline = time.monotonic() + 10
                    while time.monotonic() < online_deadline and store.get("soak-site").get("status") != "ONLINE":
                        if not worker.is_alive():
                            state = store.get("soak-site")
                            raise RuntimeError(
                                f"Cycle {cycle}: session owner stopped before ONLINE "
                                f"(status={state.get('status')}; error={state.get('error')})."
                            )
                        threading.Event().wait(0.01)
                    if store.get("soak-site").get("status") != "ONLINE":
                        session.request_stop()
                        worker.join(timeout=12)
                        raise TimeoutError(f"Cycle {cycle}: local session did not reach ONLINE.")

                    port = session.port
                    session.request_stop()
                    worker.join(timeout=12)
                    if worker.is_alive():
                        raise TimeoutError(f"Cycle {cycle}: session owner did not finish cleanup.")
                    if store.get("soak-site").get("status") != "OFFLINE" or not session.resources_released:
                        raise RuntimeError(f"Cycle {cycle}: OFFLINE was reported before resources were released.")

                    probe = socket.socket(socket.AF_INET, socket.SOCK_STREAM)
                    try:
                        probe.bind(("127.0.0.1", port))
                    finally:
                        probe.close()
                    stale_waitress = [thread.name for thread in threading.enumerate() if thread.name.startswith("waitress-")]
                    if stale_waitress:
                        raise RuntimeError(f"Cycle {cycle}: Waitress worker threads remain: {stale_waitress}")
                    current_memory, current_peak = tracemalloc.get_traced_memory()
                    peak_memory = max(peak_memory, current_peak)
                    completed_cycles = cycle
                    current_handles = current_process_handle_count()
                    if cycle % 10 == 0 or (cycles is not None and cycle == cycles):
                        handle_report = (
                            f"; Windows process handles: {current_handles}"
                            if current_handles is not None else ""
                        )
                        target = f"{cycles} cycles" if cycles is not None else f"{duration_seconds:g}s"
                        print(
                            f"{cycle} cycles ({target}); current Python allocations: "
                            f"{current_memory:,} bytes{handle_report}"
                        )
            memory_before_gc = tracemalloc.get_traced_memory()[0]
            handles_before_gc = current_process_handle_count()
            collected_objects = gc.collect()
            memory_after_gc = tracemalloc.get_traced_memory()[0]
            handles_after_gc = current_process_handle_count()
        finally:
            tracemalloc.stop()
        elapsed = time.monotonic() - started_at
        print(f"PASS: {completed_cycles} local START -> ONLINE -> STOP -> OFFLINE cycles")
        print(f"Elapsed: {elapsed:.1f} seconds")
        print(f"Peak traced Python allocation: {peak_memory:,} bytes; start: {start_memory:,} bytes")
        print(
            f"Current traced Python allocation: {memory_before_gc:,} before full GC -> "
            f"{memory_after_gc:,} bytes after GC; collected {collected_objects} objects"
        )
        if start_handles is not None and handles_before_gc is not None and handles_after_gc is not None:
            print(
                f"Windows process handles: {start_handles} at start -> {handles_before_gc} "
                f"before full GC -> {handles_after_gc} after GC"
            )
        else:
            print("Windows process handles: unavailable")


def main():
    parser = argparse.ArgumentParser(description="Run a separate local-only 1ClickHost lifecycle soak test.")
    duration_group = parser.add_mutually_exclusive_group()
    duration_group.add_argument("--cycles", type=int, help="Stop after this many clean lifecycle cycles (default: 100).")
    duration_group.add_argument(
        "--duration-seconds", type=float,
        help="Repeat clean lifecycle cycles for this duration (maximum: 28800 seconds / 8 hours).",
    )
    args = parser.parse_args()
    cycles = 100 if args.cycles is None and args.duration_seconds is None else args.cycles
    if cycles is not None and not 1 <= cycles <= 10000:
        parser.error("--cycles must be between 1 and 10000")
    if args.duration_seconds is not None and not 0 < args.duration_seconds <= 28800:
        parser.error("--duration-seconds must be greater than 0 and at most 28800")
    run(cycles, args.duration_seconds)


if __name__ == "__main__":
    main()
