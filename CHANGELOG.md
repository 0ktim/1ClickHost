# Changelog

## v0.2.2 Alpha — Modular Architecture & Startup Update

- Reorganized the monolithic application into focused `oneclickhost` packages for core lifecycle, providers, server, security, system integration, storage, localization, and UI pages.
- Added `main.py` as the official entry point and `oneclickhost/app.py` as the composition root; kept `1ClickHost.py` as a small compatibility launcher.
- Centralized application version and identity metadata in `oneclickhost/version.py` and project/data paths in `oneclickhost/paths.py`.
- Updated `Start.bat` and `bootstrap.py` to validate the modular project and launch `main.py`; retained `--no-launch` and added `--debug` console startup.
- Separated secure file streaming, HTTP Range handling, and thread-safe local request statistics into focused server modules without changing the existing response behavior.
- Fixed provider URL parsing so it validates full tokens and waits for a complete line, explicit token boundary, complete JSON event, or end of output before accepting a URL.
- Fixed Cloudflared downloads to require trusted official release metadata and a valid SHA-256 checksum; the installer now verifies the complete download before replacing the existing executable.
- Added modular architecture, server-module, URL parsing, checksum, and startup regression tests plus architecture, development, and provider documentation.
- Fixed startup imports exposed by the modular split in the logo (`PIL.Image`), tray event pump (`queue`), site-status UI, and Settings About panel (`platform`); exercised all four page constructors and first refresh.
- Preserved all five provider implementations, existing user data locations, SSH host key verification, TLS verification, Windows Job Objects, static file security, HTTP Range, and the existing dependencies.

## v0.2.1 Alpha — SSH Provider Completion Update

- Completed and live-tested the anonymous localhost.run, Pinggy, and Serveo providers alongside the existing Cloudflare and Tunnl.gg providers.
- Pinned provider SSH public keys against official published SHA-256 fingerprints, including distinct `[serveo.net]:443` known_hosts handling; strict host-key checking remains enabled.
- Added the documented blank-response SSH askpass flow for Pinggy password authentication and Serveo keyboard-interactive authentication. The fixed, app-managed helper cannot emit a non-empty credential and is tamper checked.
- Added Serveo's documented port 443 option with a limited automatic retry only after a transport failure on port 22. Authentication, host-key, forwarding, rate-limit, and policy failures do not trigger a port switch.
- Fixed Serveo URL parsing to recognize its observed anonymous `serveousercontent.com` host suffix while rejecting `console.serveo.net`, `status.serveo.net`, and other reserved hosts.
- Fixed incremental SSH output handling so a public URL can be recognized before its line-ending arrives. Output queues and diagnostic tails remain bounded.
- Identified the original activation failures: localhost.run's URL could be delayed until the SSH session channel emitted output; Pinggy and Serveo rejected standalone `ssh-keyscan` probes even though normal SSH handshakes worked; Serveo's generated anonymous URL used `serveousercontent.com`, which the earlier allowlist rejected. The fixes preserve strict fingerprint and URL validation.
- Set SSH connect timeout to 15 seconds and the configurable default URL acquisition budget to 90 seconds; public HTTPS verification remains a separate 120-second default.
- Enabled each new provider in the selector only after its controlled public Health Check, root route, STOP, and cleanup tests passed. Cloudflare remains the default and Tunnl.gg behavior is preserved.
- Updated Serveo's explicit IP-disclosure warning and refreshed provider documentation and live-test status. No extra Python packages or tunnel executables were added.
- Rechecked official provider documentation and pinned host-key fingerprints on 2026-12-01. The default Tunnl.gg mode remains a random, account-free URL; account-linked stable URLs are not used.
- Rechecked Cloudflare and Tunnl.gg with `example_site` on 2026-12-01; both passed public Health Check, root route, browser/client checks, STOP, and resource cleanup.
- Ran the complete regression suite: 101 tests, 97 passed, 4 skipped for Windows symbolic-link/hard-link permissions, 0 failed. A separate 100-cycle lifecycle soak also passed.
- Confirmed the soak process-handle count plateaued at 247 after its first server lifecycle and full garbage collection across 1-, 30-, and 100-cycle runs; it did not rise with cycle count.

## v0.2 Alpha — Native SSH Multi Tunnel Update

- Added a provider registry and per-site provider persistence with backward-compatible Cloudflare defaults. Unknown provider IDs fail closed and do not silently switch providers.
- Added guarded Windows OpenSSH detection and isolated SSH configuration/known_hosts storage. SSH server fingerprints are checked against provider-published pins; user SSH keys, agents, global SSH configuration, and global known_hosts are not used.
- Added bounded SSH output parsing, provider-specific HTTPS URL validation, provider metadata, anonymous-mode limits, and provider-specific Health Check headers.
- Added independent provider instances per site, provider-aware reconnect and logging, per-provider concurrent-tunnel caps, and a provider filter in Logs.
- Added a provider selector, per-site persistence, provider details, OpenSSH status/version check, and a manual OpenSSH check in Settings. Cloudflare remains the default.
- At the initial v0.2 release stage on 2026-11-30, Cloudflare and Tunnl.gg had passed live checks, while localhost.run, Pinggy, and Serveo remained disabled pending public verification. v0.2.1 enabled those three only after controlled live checks passed.
- Added an app-scoped bootstrap lock to prevent concurrent Start.bat processes from mutating the same virtual environment.
- Preserved TLS verification, unique session Health Checks, Retry-After handling, Windows Job Objects, local dynamic ports, file-handle security, HTTP Range, bounded logs, shutdown guard, and the existing license.
- Added SSH provider parsing, host-key, command, persistence, bootstrap-lock, and lifecycle regression coverage. No new required Python package or tunnel executable was added.

## v0.1.4 Alpha — Optimization & Polish Update

- Add Normal and Diagnostic logging modes. Normal mode summarizes essential events; Diagnostic mode retains Cloudflared INFO, WARN, and ERR messages. Rate-limit detection now requires explicit HTTP 429 or rate-limit wording and ignores incidental numbers such as ports, UUIDs, and checksums.
- Keep temporary DNS failures, connection/read timeouts, and HTTP 502/503/504/530 responses in VERIFYING while the configured deadline is active. Waiting messages are throttled, and the final failure retains its concrete cause.
- Set the default public verification window to 120 seconds and add a configurable 30/60/120/300-second periodic health-check interval.
- Keep the Edge registration gate and TLS verification. Startup now checks the unique per-session health endpoint plus a lightweight root HEAD request; recurring monitoring checks only the small unique endpoint.
- Remove the artificial 8 MiB index limit and full index reads from fingerprinting and periodic monitoring. Static file streaming, validated handles, and Range responses remain in place.
- Add a centralized SiteManager shutdown guard that rejects new starts, cancels pending restarts, and prevents delayed callbacks from opening sessions during exit.
- Replace the simple Start.bat dependency check with an isolated bootstrap helper that checks Python/pip, validates installed dependencies, fingerprints requirements, reuses valid offline environments, and preserves damaged `.venv` directories as timestamped backups before repair.
- Update Settings, README, and version display for v0.1.4 Alpha; retain bounded UI/provider/log buffers, Windows Job Objects, dynamic ports, file security, and existing tunnel transports.
- Add regression tests for delayed DNS readiness, strict rate-limit matching, lightweight index checks, large index files, shutdown gating, and isolated `.venv` recovery.

## v0.1.3 Alpha — Connectivity Fix

- Wait for Cloudflared's `Registered tunnel connection` event before starting any public HTTPS health requests. A Quick Tunnel URL alone is not treated as proof that Cloudflare Edge can route traffic.
- Log each new public URL immediately as `UNVERIFIED`, and keep copy/open actions available while the site is `VERIFYING`.
- Replace the 30-second hard cap with a configurable public verification timeout (90 seconds by default; 30–300 seconds in Settings).
- Add Automatic, QUIC, and HTTP/2 transport selection, and log Cloudflared INFO/WARN/ERR diagnostics, the registration event, and negotiated protocol in the bounded log pipeline.
- Report DNS, TLS, connection timeout, read timeout, proxy, HTTP status, and response-content failures separately, retaining a safely redacted cause. Keep standard TLS certificate verification enabled.
- Record the urllib proxy route without exposing proxy addresses; urllib continues to honor applicable Windows system proxy settings.
- Add connectivity regression coverage and a controlled live-test workflow for `example_site`.

## v0.1.2 Alpha — Reliability Update

- Fixed a race condition that could leave local HTTP servers running after Stop. Stop now cancels the session owner, closes its serving gate, and waits for that owner to release resources before reporting `OFFLINE`.
- Improved session resource ownership, cancellation, generation checks, and start-after-stop sequencing. Cleanup failures remain visible as `ERROR` with diagnostic details.
- Release Flask handler references after a successful server shutdown and rebuild them on reuse, avoiding retained server callback cycles.
- Improved Waitress shutdown ordering so worker tasks can signal the server loop before its trigger socket is closed; server and worker termination are checked.
- Fixed recovery transitions to use `RECONNECTING → VERIFYING → ONLINE` after local, process, public HTTPS, session, and generation checks.
- Excluded authenticated internal health and index probes from visitor request statistics; added separate thread-safe counters for health, blocked, failed, and generated response bytes.
- Added strict no-store headers to health/probe responses and random per-session diagnostic probe headers.
- Restored secure HTTP byte-range responses from validated open file handles, with single-range `206`, unsatisfiable `416`, conditional validators, and streamed bodies. Multiple ranges and unknown range units fall back to a full `200` response.
- Corrected `Retry-After` handling for seconds and HTTP dates, including `429` and `503`; provider-required waits are not shortened, can be cancelled by Stop, and persist as per-site cooldowns. Automatic tunnel replacement is not used to bypass a public-route rate limit.
- Added deterministic lifecycle, state-transition, health-statistics, retry, range, 1 GiB sparse-file, and parallel-request regression coverage.
- Added a separate local-only `tests/soak_lifecycle.py` test for repeated or timed session lifecycles, released ports, worker threads, traced memory, and Windows process handles. Its test doubles do not retain per-session callbacks.

## 0.1.1 Alpha — Stability & Security Update

- Added a per-session secret health endpoint and end-to-end public HTTPS checks. The app now requires the expected session response and matching root index content before setting a site to `ONLINE`.
- Added a `VERIFYING` state, bounded public health checks, retry backoff, and stop-aware reconnect behavior.
- Replaced the eight-port retry loop with a Windows-selected port bound to a socket passed directly to Waitress.
- Hardened Windows static paths against traversal, alternate data streams, reserved device names, short-name aliases, symbolic links, junctions, and other reparse points. Static responses use a validated open file handle, and files with multiple hard links are rejected.
- Created Cloudflared inside an isolated Windows Job Object at process creation, with kill-on-last-handle-close behavior and an explicit inherited-handle list.
- Kept Cloudflared stdout and stderr draining for the full process lifetime. Provider diagnostics and UI telemetry are bounded; logs use a bounded in-memory ring and rotating files.
- Added regression and stress coverage for health response validation, path security, queue limits, port allocation, process containment, and log rotation.

