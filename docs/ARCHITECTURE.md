# 1ClickHost Architecture

This document describes the current v0.2.2 source layout. It records the
architecture that is present in the project; optional target modules are not
created solely to satisfy a folder diagram.

## Runtime composition

```mermaid
flowchart TD
    Start[Start.bat] --> Bootstrap[bootstrap.py]
    Bootstrap --> Main[main.py]
    Main --> App[oneclickhost.app]
    App --> UI[ui.main_window and page mixins]
    App --> Core[core.SiteManager]
    Core --> Session[core.SiteSession]
    Session --> Server[server.StaticWebServer]
    Session --> Registry[providers.Registry]
    Registry --> CF[Cloudflare provider]
    Registry --> SSH[Shared SSH provider base]
    Session --> Health[core.health_check]
    UI --> Events[BoundedEventQueue]
    Events --> UI
```

`main.py` is the official Python entry point. `Start.bat` selects an installed
Python interpreter and delegates environment preparation to `bootstrap.py`.
The bootstrap validates the project and `.venv`, then starts `main.py` with the
environment's `pythonw.exe` for normal use or `python.exe` in `--debug` mode.
`--no-launch` prepares/checks the environment without opening the window.

`oneclickhost/app.py` composes settings, translations, logs, saved sites, the
bounded UI event queue, the site manager, and the main window. Importing the
core does not create a window, start a worker, or make a network request.

## Package and module responsibilities

| Package/module | Responsibility |
| --- | --- |
| `version.py` | Application name, version, release name, creator, copyright and ASCII HTTP User-Agent. |
| `paths.py` | Project/resource paths and existing root-relative runtime data paths. |
| `constants.py` | Shared bounded sizes, provider identifiers, limits and UI-independent constants. |
| `app.py` | Composition root and controlled application startup. |
| `core/site_manager.py` | Site registry, session replacement, start/stop-all and shutdown guard. |
| `core/site_session.py` | Single-owner per-site startup, verification, reconnect and cleanup. |
| `core/state_machine.py` | Shared legal status names and active states. SiteSession additionally checks generation and transition rules before publishing state. |
| `core/health_check.py` | Bounded HTTPS requests, proxy handling, TLS, response validation and network error classification. |
| `core/events.py` | Bounded, categorized worker-to-GUI event queue. |
| `core/utils.py` | Shared time, retry-after and formatting helpers. |
| `providers/base.py`, `registry.py` | Provider contract, provider construction and enabled-provider metadata. |
| `providers/cloudflare.py` | Quick Tunnel process, readiness and protocol diagnostics. |
| `providers/ssh_base.py` | Shared Windows OpenSSH lifecycle, output parsing and forwarding behavior. |
| `providers/localhost_run.py`, `pinggy.py`, `serveo.py`, `tunnl_gg.py` | Provider-specific command, URL, headers and limitations. |
| `server/static_server.py` | Loopback Flask/Waitress application, secure routes, dynamic socket allocation and shutdown. |
| `server/file_security.py` | Path policy, reparse-point checks and validated open handles. |
| `server/http_range.py` | Conditional responses and existing single-byte Range behavior. |
| `server/file_streaming.py` | Streaming response wrapper, byte accounting callback and handle cleanup. |
| `server/statistics.py` | Thread-safe per-server counters; internal checks are counted separately from visitor requests. |
| `security/` | Provider URL validation, SSH host keys, checksum verification and diagnostic redaction. |
| `system/windows_jobs.py` | Windows Job Object process ownership and controlled process termination. |
| `system/openssh.py`, `cloudflared_installer.py` | System OpenSSH detection and verified Cloudflared install/update. |
| `storage/` | Settings, site configuration, bounded logs and JSON persistence. |
| `localization/translator.py` | Cached Bulgarian and English translations in Python dictionaries. |
| `ui/main_window.py`, `ui/pages/`, `ui/tray.py` | Window shell, four existing pages and system tray integration. |
| `ui/components.py`, `ui/_runtime.py` | Shared icons/components and UI runtime helpers. |

`SiteSession` deliberately keeps state transitions, cancellation, generation
checks, resource registration, reconnect waits and cleanup together. Those
operations share locks and one owner for the server and tunnel resources; a
second lifecycle/reconnect controller would duplicate state or split ownership.
Likewise, window navigation and palette helpers remain in the main window while
the four detailed pages and tray are separate modules. There are no independent
dialog or theme systems in the current UI to move.

## Site and provider lifecycle

Each site has its own `SiteSession`, cancellation event, generation, local
server, dynamically selected loopback port, tunnel provider and public URL.
Stopping one session closes its serving gate and releases its own provider and
server. It does not terminate unrelated `ssh.exe` or `cloudflared.exe`
processes.

```mermaid
sequenceDiagram
    participant UI
    participant Manager as SiteManager
    participant Session as SiteSession
    participant Server as StaticWebServer
    participant Tunnel as Selected provider
    UI->>Manager: Start site
    Manager->>Session: create generation and worker
    Session->>Server: bind 127.0.0.1 on OS-selected port
    Session->>Tunnel: forward to that session's loopback port
    Tunnel-->>Session: provider-validated public HTTPS URL
    Session->>Session: wait for provider readiness and unique HTTPS health response
    Session->>Session: verify public root route
    Session-->>UI: ONLINE only after checks pass
    UI->>Manager: Stop site
    Manager->>Session: cancel current generation
    Session->>Server: close serving gate
    Session->>Tunnel: stop only owned process
    Session->>Server: stop and release socket/workers
    Session-->>UI: OFFLINE after cleanup completes
```

The public health endpoint includes a per-session identifier and secret body.
TLS certificate checks remain enabled. The root route uses the lightweight
HEAD verification; recurring monitoring requests only the small health
endpoint. A returned URL or HTTP 200 without the expected session body cannot
set the site online.

## Thread and resource boundaries

Blocking networking, provider output, process management and server lifecycle
run on worker threads. Workers enqueue bounded events. The GUI drains the queue
using its scheduled event loop and is the only layer that mutates widgets.

The SiteSession owns registered resources. Windows subprocesses are placed in
session-scoped Job Objects with kill-on-job-close behavior. `SiteManager`'s
shutdown guard rejects new starts while the app exits. The tray requests
operations through `SiteManager`; it does not manage tunnel processes itself.

## Security boundaries

- The local HTTP listener binds only to `127.0.0.1`.
- Files are checked and served from the same validated open handle; path checks
  are not replaced with a `Path.resolve()`-only policy.
- Existing traversal, sensitive-file, link/reparse-point and hard-link rules
  remain in `server/file_security.py`.
- Range responses use the validated handle and preserve streaming semantics.
- Public tunnel URLs are parsed as complete URL tokens against provider-specific
  host allowlists. Redirects are not followed for the health request.
- SSH uses isolated configuration and app-managed known-host data. TLS
  verification remains enabled for public HTTPS requests.
- Cloudflared replacement requires trusted official release metadata and a
  matching SHA-256 digest before the verified temporary file replaces the
  existing binary.
- Diagnostic output is redacted and bounded; no telemetry is sent.

## Storage and compatibility

`paths.py` resolves paths from the project/resource root, independent of the
current working directory. Existing data remains in `data/`, logs in `logs/`,
the bundled logo in `assets/`, and downloaded Cloudflared in `bin/`. This update
does not migrate or delete user settings, saved sites, or SSH known-host data.
Older saved sites without a provider continue to use Cloudflare through the
existing compatibility default.

`1ClickHost.py` remains a small compatibility launcher/re-export module. It
does not contain a second implementation of application logic.
