"""Application composition root and GUI entry point."""
from dataclasses import dataclass
from datetime import datetime
from tkinter import messagebox
from oneclickhost.constants import MAX_UI_EVENTS
from oneclickhost.core.events import BoundedEventQueue
from oneclickhost.core.site_manager import SiteManager
from oneclickhost.paths import LOG_DIR
from oneclickhost.storage.log_manager import LogManager
from oneclickhost.storage.settings import SettingsManager
from oneclickhost.storage.site_store import SiteStore
from oneclickhost.localization.translator import TranslationManager
from oneclickhost.ui.main_window import OneClickHostApp
from oneclickhost.version import APP_NAME

@dataclass
class ApplicationContext:
    settings: SettingsManager
    translations: TranslationManager
    logs: LogManager
    store: SiteStore
    event_queue: BoundedEventQueue
    sites: SiteManager

def build_context() -> ApplicationContext:
    settings=SettingsManager()
    translations=TranslationManager(settings.get("language","bg"))
    logs=LogManager(settings)
    store=SiteStore(settings,logs)
    event_queue=BoundedEventQueue(MAX_UI_EVENTS)
    sites=SiteManager(store,settings,logs,event_queue.put)
    return ApplicationContext(settings,translations,logs,store,event_queue,sites)

def create_application() -> OneClickHostApp:
    return OneClickHostApp(build_context())

def main() -> int:
    try:
        create_application().mainloop()
    except Exception as exc:
        try:
            LOG_DIR.mkdir(parents=True,exist_ok=True)
            with (LOG_DIR/"startup-error.log").open("a",encoding="utf-8") as handle:
                handle.write(f"{datetime.now().isoformat()} {type(exc).__name__}: {exc}\n")
        except OSError: pass
        try:
            messagebox.showerror(APP_NAME,f"The application could not start.\n\n{exc}\n\nSee logs/startup-error.log for details.")
        except Exception: pass
        return 1
    return 0
