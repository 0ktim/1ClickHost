"""UI page and event handlers."""
from __future__ import annotations
import queue
import threading
from typing import Any
from tkinter import messagebox
from PIL import Image, ImageDraw
from oneclickhost.version import APP_NAME

try:
    import pystray
except Exception:
    pystray = None

class TrayMixin:
    def _process_events(self) -> None:
        if self.closing:
            return
        refresh_home = False
        refresh_sites = False
        refresh_logs = False
        for _ in range(250):
            try:
                event = self.event_queue.get_nowait()
            except queue.Empty:
                break
            kind = event.get("kind")
            if kind == "site":
                site = event.get("site") or {}
                if event.get("log"):
                    pass
                if site.get("status") == "ERROR":
                    self._show_toast(str(site.get("error") or self.t("error")))
                if self.current_page == "home":
                    refresh_home = True
                elif self.current_page == "sites":
                    refresh_sites = True
                elif self.current_page == "logs":
                    refresh_logs = True
            elif kind == "notification":
                self._show_toast(str(event.get("message") or self.t("error")))
            elif kind == "metrics":
                if self.current_page == "home":
                    refresh_home = True
                elif self.current_page == "sites":
                    refresh_sites = True
            elif kind == "published":
                site = self.store.get(event.get("site_id", ""))
                if self.settings.get("auto_copy_url", False):
                    self._copy_text(event.get("url", ""))
                if self.settings.get("notify_success", True):
                    name = site.get("name", "") if site else ""
                    self._show_toast(f"{self.t('session_started')}  {name}")
            elif kind == "url_changed":
                self._show_toast(f"{self.t('public_address')}: {event.get('url', '')}")
            elif kind == "progress":
                site = self.store.get(event.get("site_id", ""))
                if self.current_page == "home" and site and site["id"] == self.selected_site_id:
                    self.home_status.configure(
                        text=str(event.get("message", self.t("starting"))),
                        text_color=self.colors["warning"],
                    )
            elif kind == "update_progress":
                if hasattr(self, "cloudflared_version_label") and self.cloudflared_version_label.winfo_exists():
                    percent = event.get("percent", 0)
                    self.cloudflared_version_label.configure(
                        text=f"{self.t('download_progress')}: {percent}%"
                    )
            elif kind == "update_check_done":
                latest = event.get("latest", "")
                installed = event.get("installed", "")
                if hasattr(self, "cloudflared_version_label") and self.cloudflared_version_label.winfo_exists():
                    self.cloudflared_version_label.configure(
                        text=f"{self.t('installed_version')}: {installed or self.t('not_installed')} · {latest}"
                    )
                if latest and latest != installed:
                    self._show_toast(f"{self.t('update_available')}: {latest}")
                else:
                    self._show_toast(self.t("latest_version"))
            elif kind == "ssh_check_done":
                if hasattr(self, "ssh_status_label") and self.ssh_status_label.winfo_exists():
                    available = bool(event.get("available"))
                    detail = (str(event.get("version") or "") + " · " + self.t("ssh_source")) if available else self.t("ssh_missing")
                    status_text = self.t("ssh_available") if available else self.t("ssh_unavailable")
                    self.ssh_status_label.configure(
                        text=f"{self.t('ssh_client')}: {status_text}" + (f" — {detail}" if detail else ""),
                        text_color=self.colors["success"] if available else self.colors["warning"],
                    )
                if not event.get("available"):
                    self._show_toast(self.t("ssh_missing"))
            elif kind in ("update_check_error", "update_error"):
                self.logs.add("ERROR", "App", "Cloudflare", str(event.get("message", "")))
                self._show_toast(f"{self.t('version_error')} {str(event.get('message', ''))[:120]}")
                if self.current_page == "logs":
                    refresh_logs = True
            elif kind == "update_done":
                if hasattr(self, "cloudflared_version_label") and self.cloudflared_version_label.winfo_exists():
                    self.cloudflared_version_label.configure(
                        text=f"{self.t('installed_version')}: {event.get('version', '')}"
                    )
                self.logs.add("OK", "App", "Cloudflare", f"Cloudflared {event.get('version', '')} installed.")
                self._show_toast(f"Cloudflared {event.get('version', '')}")
                if self.current_page == "logs":
                    refresh_logs = True
        if refresh_home and self.current_page == "home":
            self._refresh_home()
        if refresh_sites and self.current_page == "sites":
            self._refresh_sites_page()
        if refresh_logs and self.current_page == "logs":
            self._render_logs()
        self.after(100, self._process_events)


    def _refresh_visible_page(self) -> None:
        if self.closing:
            return
        if self.current_page == "home":
            self._refresh_home()
        elif self.current_page == "sites":
            self._refresh_sites_page()
        elif self.current_page == "logs":
            self._render_logs()
        self.after(1000, self._refresh_visible_page)


    def _on_minimize(self, _event: Any = None) -> None:
        if self.closing or not self.settings.get("minimize_to_tray", False):
            return
        self.after(100, self._move_to_tray_if_minimized)


    def _move_to_tray_if_minimized(self) -> None:
        try:
            if self.state() != "iconic" or self.closing:
                return
        except Exception:
            return
        if pystray is None or Image is None or ImageDraw is None:
            return
        if self.tray_icon:
            self.withdraw()
            return
        try:
            image = Image.new("RGBA", (64, 64), (8, 15, 30, 255))
            draw = ImageDraw.Draw(image)
            draw.ellipse((8, 16, 56, 56), fill=(22, 135, 255, 255), outline=(80, 194, 255, 255), width=3)
            draw.line((32, 47, 32, 23), fill=(255, 255, 255, 255), width=5)
            draw.line((22, 33, 32, 23, 42, 33), fill=(255, 255, 255, 255), width=5)
            menu = pystray.Menu(
                pystray.MenuItem(APP_NAME, self._tray_restore, default=True),
                pystray.MenuItem(self.t("nav_settings"), self._tray_settings),
                pystray.MenuItem(self.t("stop_all"), self._tray_stop_all),
                pystray.MenuItem(self.t("exit"), self._tray_quit),
            )
            self.tray_icon = pystray.Icon(APP_NAME, image, APP_NAME, menu)
            threading.Thread(target=self.tray_icon.run, name="system-tray", daemon=True).start()
            self.withdraw()
        except Exception as exc:
            self.logs.add("WARNING", "App", "Tray", str(exc))
            self.tray_icon = None


    def _tray_restore(self, _icon: Any = None, _item: Any = None) -> None:
        if not self.closing:
            self.after(0, self._restore_from_tray)


    def _tray_settings(self, _icon: Any = None, _item: Any = None) -> None:
        if not self.closing:
            self.after(0, lambda: (self._restore_from_tray(), self.show_page("settings"))
                       if not self.closing else None)


    def _restore_from_tray(self) -> None:
        if self.closing:
            return
        if self.tray_icon:
            try:
                self.tray_icon.stop()
            except Exception:
                pass
            self.tray_icon = None
        self.deiconify()
        self.state("normal")
        self.lift()
        self.focus_force()


    def _tray_stop_all(self, _icon: Any = None, _item: Any = None) -> None:
        if not self.closing:
            self.after(0, lambda: self.sites.stop_all() if not self.closing else None)


    def _tray_quit(self, _icon: Any = None, _item: Any = None) -> None:
        if not self.closing:
            self.after(0, self.request_close)


    def request_close(self) -> None:
        if self.closing:
            return
        active = self.sites.active_count()
        if active and self.settings.get("confirm_on_exit", True):
            if not messagebox.askyesno(self.t("app_version"), self.t("exit_confirm"), parent=self):
                return
        self.closing = True
        self.sites.begin_shutdown()
        self.settings.save()
        if self.tray_icon:
            try:
                self.tray_icon.stop()
            except Exception:
                pass
        self.title(f"{APP_NAME} — stopping")
        worker = threading.Thread(target=self.sites.shutdown, kwargs={"timeout": 12.0}, name="app-shutdown", daemon=True)
        worker.start()
        self._wait_for_shutdown(worker)


    def _wait_for_shutdown(self, worker: threading.Thread) -> None:
        if worker.is_alive():
            self.after(100, lambda: self._wait_for_shutdown(worker))
            return
        try:
            self.logs.add("INFO", "App", "Shutdown", "Application closed; its site servers and tunnel processes were stopped.")
            self.settings.save()
            self.logs.close()
        except OSError:
            pass
        try:
            self.destroy()
        except Exception:
            pass
