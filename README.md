1ClickHost v0.2.2 Alpha — Modular Architecture & Startup Update
=======================

1ClickHost serves a static website from a folder you choose and can expose it
through a temporary Cloudflare Quick Tunnel or one of four live-tested
anonymous SSH providers. Cloudflare remains the default.

START
-----
1. Install Python 3.11 or newer for Windows if it is not already installed.
2. Double-click Start.bat.
3. On first launch, bootstrap.py creates .venv and installs the libraries listed
   in requirements.txt. Later launches reuse the environment when its
   requirements fingerprint and installed packages are valid. A damaged .venv
   is preserved under a timestamped .venv.broken-* name before recovery.
   Cloudflared is downloaded from the official Cloudflare GitHub release when
   the first site is started.
4. Choose a folder containing index.html or index.htm, choose a tunnel provider,
   then select Start.
5. Confirm public access. Share the HTTPS address shown by the app.

MODULAR APPLICATION LAYOUT
--------------------------
main.py is the official Python entry point. Start.bat continues to be the
normal user entry point and calls bootstrap.py, which checks the local Python
environment and starts main.py from .venv. Use Start.bat --debug to keep the
Python console visible during startup diagnosis. The old 1ClickHost.py file is
a small compatibility launcher; implementation code lives in oneclickhost/.

The oneclickhost package separates application composition, core site
lifecycle, individual tunnel providers, the loopback static server, filesystem
and URL security, Windows process management, storage, localization, and UI
pages. Application version metadata is defined in oneclickhost/version.py;
project, asset, and existing root-relative data paths are defined in
oneclickhost/paths.py. Existing settings, saved sites, SSH known hosts, and
logs remain in their current project folders; this update does not move them.

The server's secure file route, HTTP Range conditionals, streamed response
cleanup, and per-site request counters are separated into focused modules under
oneclickhost/server/. Developer documentation is in docs/ARCHITECTURE.md,
docs/DEVELOPMENT.md, and docs/PROVIDERS.md.

This update also makes Cloudflared downloads fail closed if official release
metadata or a SHA-256 checksum is missing, malformed, mismatched, or points to
an unexpected asset URL. Provider output parsing validates the entire URL
token and does not accept a URL prefix while the token may still continue.

The public address is shown as unverified until Cloudflared registers a
connection with Cloudflare Edge (or the selected SSH provider accepts its
reverse forward), the unique session health endpoint responds,
and a lightweight HTTPS HEAD request confirms the public root route. The
default public confirmation window is 120 seconds. Periodic monitoring checks
only the small unique health endpoint every 60 seconds by default. Choose
Automatic, QUIC, or HTTP/2 in Settings. Public check interval, maximum
confirmation time, and Normal or Diagnostic logging are configurable there.

The included example_site folder is a small site for local testing. It is never
published automatically.

Supported Tunnel Providers
--------------------------
Official documentation was reviewed on 2026-12-01. The status column records
the latest prior successful controlled `example_site` test for each provider;
it is not a general availability guarantee and does not mean the separate
v0.2.2 DNS-blocked recheck succeeded. See the verification report at the end.

Provider         | Anonymous mode and client                    | Limits, URL and visitor behavior                       | Controlled live status
-----------------|----------------------------------------------|--------------------------------------------------------|----------------------
Cloudflare       | Quick Tunnel; bundled cloudflared.exe        | Temporary URL; no account or API key                  | IMPLEMENTED AND LIVE TESTED
Tunnl.gg         | Random SSH URL; Windows OpenSSH Client       | 3 tunnels/IP, 5 GB/day/IP, 2 h idle, 24 h max; warning | IMPLEMENTED AND LIVE TESTED
localhost.run    | `nokey@localhost.run`; Windows OpenSSH       | Temporary `.lhr.life`; speed limits may apply         | IMPLEMENTED AND LIVE TESTED
Pinggy           | Anonymous SSH on port 443; Windows OpenSSH   | Up to 60 min/session; browser interstitial            | IMPLEMENTED AND LIVE TESTED
Serveo           | Anonymous SSH on port 22 or 443; Windows OpenSSH | Temporary URL; warning; subdomain exposes source IP | IMPLEMENTED AND LIVE TESTED

Official provider documentation:

Cloudflare Quick Tunnels: https://developers.cloudflare.com/cloudflare-one/connections/connect-networks/do-more-with-tunnels/trycloudflare/
localhost.run: https://localhost.run/docs/ ; https://localhost.run/docs/cli ; https://localhost.run/docs/security
Pinggy: https://pinggy.io/ ; https://pinggy.io/docs/ ; https://pinggy.io/docs/usages/ ; https://pinggy.io/docs/http_tunnels/screening/
Serveo: https://serveo.net/docs/ ; https://serveo.net/terms/ ; https://status.serveo.net/
Tunnl.gg: https://tunnl.gg/docs ; https://tunnl.gg/stable-urls ; https://tunnl.gg/pricing

Each provider has a validated URL suffix, isolated SSH process, and
provider-specific diagnostic headers. Serveo's anonymous generated subdomain
exposes the originating public IP address; the app asks for explicit
acknowledgement before starting it. Pinggy and Serveo display warning pages to
ordinary browser visitors. The app's documented diagnostic headers allow its
internal Health Check and root route to be verified; they do not remove the
visitor warning page. All five providers passed controlled tests with
example_site: localhost.run, Pinggy, and Serveo on 2026-11-30; Cloudflare and
Tunnl.gg were rerun on 2026-12-01. Tunnl.gg's random URL mode does not require an
account; stable URLs require an account and registered SSH key, so 1ClickHost
does not use that mode. Public URLs are temporary and can change between
sessions.

Windows OpenSSH Client is an optional Windows feature and may not be installed.
If needed, enable “OpenSSH Client” under Settings > System > Optional features
> Add an optional feature. OpenSSH Server is not needed. The app does not
install SSH automatically, open inbound ports, or change firewall settings.
The tunnel provider terminates HTTPS at its edge; HTTPS does not mean end-to-end
encryption all the way to the local HTTP server. Review the selected folder
before publishing it.

Microsoft OpenSSH for Windows: https://learn.microsoft.com/en-us/windows-server/administration/OpenSSH/openssh-overview

SECURITY
--------
Only GET and HEAD are served. The local server listens on 127.0.0.1. Directory
listings are disabled. Traversal, alternate data streams, reserved Windows
device names, short-name aliases, symbolic links, junctions, other reparse
points, and files with multiple hard links are blocked. Static files are served
through the validated open file handle. Common secrets, configuration, and
backup files are blocked. These filters cannot detect secrets embedded in
HTML, JavaScript, images, or other files you choose to publish. Anyone with
the Quick Tunnel URL can access the published files.

LIMITATIONS
-----------
Cloudflare Quick Tunnel addresses are temporary and can change each time the
tunnel is restarted. Cloudflare does not provide an uptime guarantee for Quick
Tunnels. They are intended for development and sharing previews, not permanent
production hosting. A Quick Tunnel supports up to 200 in-flight requests and
does not support Server-Sent Events (SSE).

CONFIGURATION AND LOGS
----------------------
Settings and the saved site list are stored locally in data. Logs are stored
in logs and rotate according to the configured size limit. Normal logging keeps
essential events concise; Diagnostic mode includes Cloudflared INFO, WARN, and
ERR lines. The in-memory event ring and provider queue remain bounded. The app
stops its own site servers and tunnel processes when it exits; the shutdown
guard rejects new starts and cancels pending restarts during exit.

### Creator & Developer

1ClickHost is created and developed by 0ktim.

Your PC. Your Website. Your Freedom.

GitHub: [https://github.com/0ktim](https://github.com/0ktim)

Copyright © 2026 0ktim.

PROJECT LICENSE
---------------
No project-level license has been specified in this initial GitHub snapshot. The dependency license references below apply only to those dependencies and do not license 1ClickHost.

LICENSES
--------
Application dependencies are listed in requirements.txt. Their licenses are
available from the respective projects: CustomTkinter (MIT), Flask (BSD-3),
Waitress (ZPL-2.1), Pillow (HPND), and pystray (LGPL-3.0).

Cloudflared is distributed by Cloudflare under the Cloudflare License. The
official source is https://github.com/cloudflare/cloudflared/releases

STABILITY AND SECURITY UPDATE — v0.1.1
-------------------------------------
Automatic local ports are allocated by Windows and handed to Waitress as a
pre-bound socket. Public publishing is marked ONLINE only after an HTTPS check
confirms a per-session secret endpoint and the current index page without
following redirects. The app retries transient checks with bounded backoff.

Static file requests reject traversal, Windows alternate data streams, reserved
device names, short-name aliases, symbolic links, junctions, and other
reparse-point paths. Files are served through the validated open file handle;
files with multiple hard links are rejected. Directory listing and uploads
remain disabled. Files chosen for publishing should still be reviewed for
embedded secrets.

Each Cloudflared process is created in a private Windows Job Object configured
to terminate contained child processes when the last job handle closes. Output
is continuously drained into bounded queues. In-memory logs and rotated log
files have fixed size limits. Automatic selection can use any TCP port Windows
allocates; the number of sites is not capped by a fixed port retry count.

Verification limits: startup checks confirm the current session endpoint and
that the public root route answers HEAD from the machine running 1ClickHost.
The app does not download or hash the entire index file as part of health
monitoring. It does not guarantee availability from every network or country.
Quick Tunnel URLs remain temporary and are intended for previews and testing
rather than permanent hosting.

OPTIMIZATION & POLISH UPDATE — v0.1.4 Alpha
-----------------------------------------
Normal and Diagnostic logging modes keep routine publishing events readable
while retaining detailed provider diagnostics on demand. Temporary DNS and
Cloudflare edge-route failures remain in VERIFYING with rate-limited waiting
messages; the configured verification deadline defaults to 120 seconds.

Periodic public monitoring now checks only the unique, small session endpoint;
startup uses a root HEAD request. Index files have no artificial 8 MiB health
check limit, and their contents are streamed by the local server. Settings add
a 30/60/120/300-second monitoring interval. A centralized shutdown guard blocks
new starts and cancels restart callbacks during exit. Start.bat now validates
the Python environment and requirements fingerprint, reuses valid offline
dependencies, and preserves a damaged .venv before recreating it.

CONNECTIVITY UPDATE — v0.1.3 Alpha
----------------------------------
Cloudflared's temporary hostname may be printed before its Edge connection is
registered. 1ClickHost now waits for the `Registered tunnel connection` event
before checking the unique HTTPS health endpoint. Diagnostics identify DNS,
TLS, connection/read timeouts, proxy errors, HTTP statuses, and content
mismatches. HTTPS certificate verification remains enabled. The configured
urllib system proxy route is honored and logged without exposing its address.
The transport protocol can be selected in Settings; Automatic is the default.

STABILITY AND RELIABILITY UPDATE — v0.1.2 Alpha
-----------------------------------------------
Stop now cancels the active session owner. That worker closes the serving gate,
then releases the local server and tunnel before the app reports OFFLINE. New
requests receive HTTP 503 after Stop is requested. If cleanup cannot confirm
that resources have stopped, the site is reported as ERROR with a diagnostic.
Starting a replacement session is held until the previous worker has finished
and released its resources.

Waitress workers are shut down while the server trigger is still available to
them. Accepted channels are closed before the server loop is joined. The
application checks the worker and server loop shutdown instead of marking the
site OFFLINE after a timeout.

Internal health checks use a per-session random probe header and cache-busting
query values. Valid internal checks do not increment the visitor request count;
the health endpoint uses Cache-Control: no-store, no-cache, must-revalidate,
max-age=0, Pragma: no-cache, and Expires: 0. The HTTP request count is a request
count, not a unique visitor count. The private probe header is diagnostic and
is not an authentication mechanism.

Static files support one HTTP byte range from the same validated open file
handle used for normal responses. GET ranges return 206 with exact Content-Range
and Content-Length headers. Unsatisfiable ranges return 416. HEAD ignores Range.
Multiple ranges and unknown range units are ignored and served as a full 200
response; multipart/byteranges is not supported. Conditional requests include
ETag, Last-Modified, If-None-Match, If-Modified-Since, and If-Range handling.
File bodies are streamed; a range does not load the entire file into memory.

Cloudflare Retry-After values in seconds or HTTP-date format are not shortened.
Delays are cancellation-aware. Delays above the app's 24-hour automatic-wait
policy stop automatic retries and persist a per-site cooldown so pressing Start
does not send an early request. The app does not create a new tunnel to bypass
a public-route rate limit. Cloudflare Quick Tunnels remain temporary and are
subject to Cloudflare availability and request limits.

TESTS
-----
Run the automated regression suite from the project folder:

    .venv\Scripts\python.exe -m unittest discover -s tests -v

The separate local-only lifecycle soak test uses a simulated tunnel and real
local Waitress servers. It does not create public tunnels:

    .venv\Scripts\python.exe -m tests.soak_lifecycle --cycles 100

The soak test checks each session's final status, released port, Waitress worker
threads, traced Python allocations, and Windows process handles before and after
a final full garbage collection. It is separate from the normal unit suite
because 100 real server lifecycles take longer to run.
For a timed run, use `--duration-seconds 7200` for two hours (maximum eight
hours); the current lifecycle is allowed to finish before the run exits. The
Windows process handle count is also reported when the standard Windows API is
available.

One optional live integration test uses a single real Cloudflare Quick Tunnel
and a generated temporary site (no user folder or credentials):

    .venv\Scripts\python.exe tests\live_cloudflare.py

It checks HTTPS health, the session and index content, forwarded probe header,
health cache headers, one byte-range response, local port release, Cloudflared
shutdown, and that the session-specific health body is no longer public. Run it
only when the machine has internet access; it creates one temporary public URL.

The SSH live-test harness uses only example_site and runs one provider per
invocation. It verifies the pinned host key, public URL, unique Health Check,
root content with curl.exe and Python urllib, Edge headless behavior, process
shutdown, local port release, and post-STOP public responses:

    .venv\Scripts\python.exe tests\live_ssh_provider.py --provider tunnl_gg

Other accepted provider IDs are localhost_run, pinggy, and serveo. Those tests
may stop at documented host-key or provider-readiness failures; an unsuccessful
attempt never enables that provider in the application.

VERIFICATION LIMITS
-------------------
Windows symbolic-link and Range-to-symbolic-link tests are skipped when the
current Windows account cannot create symbolic links; the application does not
change Developer Mode or system security settings. Cloudflare's HTTP header
documentation says request headers are passed to the origin, but this does not
replace running the optional live Quick Tunnel integration test. A local health
check does not guarantee global availability, and already delivered or
browser-cached content cannot be remotely removed after Stop.

CONTROLLED LIVE CONNECTIVITY CHECK — 2026-11-30
----------------------------------------------
On the test network, Cloudflared returned the temporary hostname before its
Edge registration. An immediate public DNS lookup returned getaddrinfo failed.
The app waited for Edge registration and kept transient DNS failure in
VERIFYING; the final controlled run passed the app health check after 5.09
seconds. Another controlled run observed a 62.16-second delay, so the 120-second
confirmation window accommodates real DNS/route propagation that can exceed
the previous 30-second limit.

The complete final run passed the example_site root route and unique health
endpoint through curl.exe and Python urllib; Microsoft Edge headless rendered
the expected page title. Python urllib confirmed the health body and no-store
headers. After Stop, the health endpoint returned HTTP 502 and the local port
was released. This is one network's result, not a global availability promise.

CONNECTIVITY AND LIFECYCLE RECHECK — 2026-12-01
-----------------------------------------------
Cloudflare Quick Tunnel returned its URL after 5.42 seconds and registered with
Edge after 5.91 seconds using QUIC. The application Health Check passed after
10.95 seconds. curl.exe, Python urllib, and headless Microsoft Edge verified
the example_site index; curl.exe and urllib also verified the unique session
Health Check. After Stop, the local port was released and the unique endpoint
no longer served the session.

Tunnl.gg returned a random public URL after 0.77 seconds. The application
Health Check passed after 0.70 seconds; urllib verified both the unique health
response and root page, and curl.exe verified the root page. Edge displayed
Tunnl.gg's visitor warning page. After Stop, the SSH process ended, the local
port was released, and neither the session endpoint nor example_site was
served.

The full automated suite passed 101 tests with 4 environment-dependent skips
and no failures. The 4 skips require symbolic-link or hard-link permissions
unavailable to the current Windows account/filesystem. The 100-cycle local
lifecycle soak test passed in 110.2 seconds. Windows process handles varied
between cycles and settled at 247 after garbage collection in the 1-, 30-, and
100-cycle runs; this is a measured process-level count, not a claim that every
Windows handle belongs to a site session.

MODULAR ARCHITECTURE RECHECK — 2026-12-01
----------------------------------------
The v0.2.1 controlled public results above are historical results from their
recorded dates. A separate v0.2.2 recheck performed on 2026-12-01 from the
development environment could not resolve the public provider hosts: Cloudflare's
`api.trycloudflare.com`, `localhost.run:22`, `free.pinggy.io:443`,
`serveo.net:22`, and `proxy.tunnl.gg:22` all failed at DNS lookup. Cloudflared
reported `lookup api.trycloudflare.com: no such host` and exited with code 1
before creating a tunnel; Windows OpenSSH reported “No such host is known” for
the SSH targets. No public URL was issued, so public HTTPS health,
root-page, browser, and post-STOP checks could not run. This is a DNS/network
limitation of that run and does not establish that a provider rejected the
connection. The v0.2.2 public results in this snapshot remain unverified; the
successful v0.2.1 results above do not establish a successful v0.2.2 retest.

The modular package contains 53 Python modules (6,345 lines at this recheck).
The exact v0.2.1 monolith source is not present in this working directory, so
an exact before/after source-line comparison could not be reproduced. The
existing 101-test baseline was 97 passed, 4 skipped, and 0 failed in 45.5
seconds.

The final v0.2.2 automated run completed 125 tests: 121 passed, 4 skipped, and
0 failed in 50.662 seconds. The four skips require symbolic-link or hard-link
permissions unavailable to this Windows account/filesystem. The 100-cycle
local lifecycle soak passed in 106.9 seconds. It measured a 652,021-byte traced
Python allocation peak and Windows process handles at 226 initially, 252
before full garbage collection, and 247 after collection. These are
process-level handle counts; they cannot be attributed solely to 1ClickHost.

A Windows GUI constructor smoke rendered and switched through Home, Sites,
Logs, and Settings with a temporary saved `example_site`, then exercised the
first periodic refresh and empty UI event queue without callback errors.
`Start.bat --no-launch` and `compileall` also passed. No provider tunnel was
created by this GUI smoke.

Measured performance comparison (unmeasured values are left explicit):

Metric                         | v0.2.1 baseline                 | v0.2.2 recheck                  | Difference
------------------------------|---------------------------------|---------------------------------|---------------------
Application startup time      | NOT MEASURED                    | NOT MEASURED                    | NOT MEASURED
Idle CPU / idle RAM           | NOT MEASURED                    | NOT MEASURED                    | NOT MEASURED
RAM with one/multiple sites   | NOT MEASURED                    | NOT MEASURED                    | NOT MEASURED
Worker threads                | NOT MEASURED                    | NOT MEASURED                    | NOT MEASURED
Windows process handles       | 247 after full GC in soak       | 247 after full GC in soak       | 0 at this checkpoint
Managed process count         | NOT MEASURED                    | NOT MEASURED                    | NOT MEASURED
Periodic HTTP requests        | NOT MEASURED                    | NOT MEASURED                    | NOT MEASURED
Normal log records            | NOT MEASURED                    | NOT MEASURED                    | NOT MEASURED
Time to ONLINE                | 10.95s Cloudflare; 0.70s Tunnl  | NOT MEASURED (DNS blocked)      | NOT MEASURED

The final test suite is 24 tests larger than the 101-test baseline and took
5.162 seconds longer in this run; this is test-suite duration, not application
startup or runtime performance. No Python dependencies or tunnel executables
were added, and `requirements.txt` is unchanged.
