# Development Guide

## Start the application

On Windows, install Python 3.11 or newer and double-click `Start.bat`. It sets
the project directory, selects a working Python interpreter, and calls
`bootstrap.py`. Bootstrap creates or repairs `.venv` only when needed, checks
the dependency fingerprint, then starts the official `main.py` entry point.
Normal startup uses `.venv\Scripts\pythonw.exe`; diagnostics can keep the
console visible with:

```bat
Start.bat --debug
```

Prepare or check the local environment without opening the UI with:

```bat
Start.bat --no-launch
```

For direct development startup after the environment is ready:

```powershell
.\.venv\Scripts\python.exe .\main.py
```

Do not install dependencies during every run. `requirements.txt` is the
dependency source; the current release does not add a separate SSH library or
another tunnel executable.

## Run automated tests

Use the project interpreter from the project root:

```powershell
.\.venv\Scripts\python.exe -m unittest discover -s tests -v
```

Keep public provider tests separate from the unit suite. Those tests create a
temporary public tunnel using only `example_site`, perform bounded checks, and
stop the tunnel in cleanup:

```powershell
.\.venv\Scripts\python.exe -m tests.live_cloudflare
.\.venv\Scripts\python.exe -m tests.live_ssh_provider --provider localhost_run
```

The SSH test accepts `localhost_run`, `pinggy`, `serveo`, or `tunnl_gg`. A live
test is subject to network access, provider availability, and provider limits;
mock tests are not live-test evidence. Never point these test scripts at
personal site content.

Run the local-only lifecycle soak separately; it creates no public tunnels:

```powershell
.\.venv\Scripts\python.exe -m tests.soak_lifecycle --cycles 100
```

Syntax/import/startup checks can be run with:

```powershell
.\.venv\Scripts\python.exe -m compileall -q oneclickhost main.py 1ClickHost.py bootstrap.py
.\.venv\Scripts\python.exe bootstrap.py --no-launch
```

## Add or change UI code

- Keep the window shell, navigation, page mixins and tray under `oneclickhost/ui/`.
- Put page-specific controls in the matching `ui/pages/*.py` module.
- Reuse existing button, panel, icon and label helpers instead of adding a new
  widget framework.
- Keep theme-dependent colors consistent with the existing palette and test
  both light and dark appearance.
- Use `self.after` or the bounded UI event queue to update widgets. Never call
  CustomTkinter widget methods from a worker thread.
- Add user-visible text in both `BG` and `EN` dictionaries in
  `localization/translator.py`; preserve formatting placeholders.

## Change core behavior

- Keep the `core` package free of GUI imports.
- Keep site state and resources session-scoped. A SiteSession remains the sole
  owner of its server and provider objects.
- Preserve generation checks, cancellation, the serving gate, Job Object
  ownership and shutdown guard.
- Keep provider-specific behavior inside the provider implementation; shared
  health and process behavior belongs in the existing core/system modules.
- Use complete provider URL validation and do not weaken TLS or SSH host-key
  verification to make a test pass.
- Add a regression test for behavior changes before updating docs.

## Import boundaries

Use absolute package imports such as `from oneclickhost.server.http_range
import apply_file_conditionals`. Do not import `main.py` to reach constants,
do not use `sys.path` edits in application modules, and do not add heavy startup
work to package `__init__.py` files. Keep the dependency direction documented
in [ARCHITECTURE.md](ARCHITECTURE.md).

## Startup troubleshooting

- If `Start.bat` says Python is unavailable, install Python 3.11+ from
  <https://www.python.org/downloads/windows/> and start again.
- If `.venv` is damaged, bootstrap preserves it as `.venv.broken-*` before
  rebuilding. Review that backup manually; it is not deleted automatically.
- `Start.bat --debug` keeps the Python console visible. Startup failures are
  also appended to `logs/startup-error.log` when the UI composition is reached.
- `Start.bat --no-launch` checks the local environment without opening the GUI.
- Do not delete `data/`, `logs/`, or `.venv.broken-*` as a generic troubleshooting
  step; they can contain user configuration or diagnostic evidence.
