"""Compatibility launcher; application implementation lives in oneclickhost."""
from oneclickhost.app import main
from oneclickhost.ui.main_window import OneClickHostApp

if __name__ == "__main__":
    raise SystemExit(main())
