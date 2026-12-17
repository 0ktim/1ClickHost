"""UI page and event handlers."""
from __future__ import annotations
import os
import tkinter as tk
import webbrowser
from datetime import datetime
from pathlib import Path
from typing import Any, Callable
import customtkinter as ctk
from tkinter import filedialog, messagebox
from oneclickhost.constants import DEFAULT_PROVIDER_ID
from oneclickhost.core.state_machine import ACTIVE_STATUSES
from oneclickhost.server.file_security import SecurityManager

class HomePageMixin:
    def _build_home(self) -> None:
        frame = ctk.CTkScrollableFrame(
            self.content, fg_color="transparent",
            scrollbar_button_color=self.colors["border"],
        )
        frame.grid(row=0, column=0, sticky="nsew", padx=20, pady=16)
        frame.grid_columnconfigure(0, weight=1)
        title = self._title_block(frame, self.t("home_title"), self.t("home_subtitle"), None)
        title.grid(row=0, column=0, sticky="ew", pady=(0, 14))

        folder_panel = self._panel(frame)
        folder_panel.grid(row=1, column=0, sticky="ew", pady=(0, 12))
        folder_panel.grid_columnconfigure(0, weight=1)
        self._label(folder_panel, self.t("site_folder"), 16, "bold").grid(
            row=0, column=0, columnspan=2, sticky="w", padx=16, pady=(14, 8)
        )
        self.home_path_var = tk.StringVar(value=self.selected_folder)
        self.home_path_entry = self._entry(folder_panel, self.home_path_var)
        self.home_path_entry.grid(row=1, column=0, sticky="ew", padx=(16, 8), pady=(0, 14))
        self.home_path_entry.bind("<KeyRelease>", self._on_home_path_edited)
        self.home_choose_button = self._button(
            folder_panel, self.t("choose"), self.choose_home_folder, width=120
        )
        self.home_choose_button.grid(row=1, column=1, sticky="e", padx=(0, 16), pady=(0, 14))

        control = self._panel(frame)
        control.grid(row=2, column=0, sticky="ew", pady=(0, 12))
        control.grid_columnconfigure(0, weight=1)
        provider_row = ctk.CTkFrame(control, fg_color="transparent")
        provider_row.grid(row=0, column=0, sticky="ew", padx=16, pady=(12, 4))
        provider_row.grid_columnconfigure(1, weight=1)
        self._label(provider_row, self.t("provider"), 13, "bold").grid(row=0, column=0, sticky="w", padx=(0, 12))
        self.home_provider_ids = self._available_provider_ids()
        self.home_provider_labels = [self._provider_title(item) for item in self.home_provider_ids]
        self.home_provider_label_to_id = dict(zip(self.home_provider_labels, self.home_provider_ids))
        selected_provider = self._selected_site()
        initial_provider_id = (
            str(selected_provider.get("provider") or DEFAULT_PROVIDER_ID) if selected_provider
            else str(self.settings.get("default_provider", DEFAULT_PROVIDER_ID))
        )
        if initial_provider_id not in self.home_provider_ids:
            initial_provider_id = DEFAULT_PROVIDER_ID
        self.pending_provider_id = initial_provider_id
        self.home_provider_var = tk.StringVar(value=self._provider_title(initial_provider_id))
        self.home_provider_menu = ctk.CTkOptionMenu(
            provider_row, variable=self.home_provider_var, values=self.home_provider_labels,
            command=self._on_home_provider_change, width=260,
        )
        self.home_provider_menu.grid(row=0, column=1, sticky="w")
        self.home_provider_details = self._label(
            provider_row, self._provider_description(initial_provider_id), 10, color=self.colors["muted"],
            wraplength=560,
        )
        self.home_provider_details.grid(row=1, column=0, columnspan=2, sticky="w", pady=(4, 0))

        controls = ctk.CTkFrame(control, fg_color="transparent")
        controls.grid(row=1, column=0, sticky="ew", padx=16, pady=(5, 6))
        for column in (0, 1):
            controls.grid_columnconfigure(column, weight=1)
        self.home_start_button = self._button(
            controls, self.t("start"), self.start_selected, primary=True, height=48
        )
        self.home_start_button.grid(row=0, column=0, sticky="ew", padx=(0, 8))
        self.home_stop_button = self._button(
            controls, self.t("stop"), self.stop_selected, height=48
        )
        self.home_stop_button.grid(row=0, column=1, sticky="ew", padx=(8, 0))
        self.home_status = self._label(control, self._status_text("OFFLINE"), 15, "bold", self.colors["muted"])
        self.home_status.grid(row=2, column=0, sticky="w", padx=20, pady=(0, 14))

        addresses = ctk.CTkFrame(frame, fg_color="transparent")
        addresses.grid(row=3, column=0, sticky="ew", pady=(0, 12))
        for column in (0, 1):
            addresses.grid_columnconfigure(column, weight=1)
        self.public_entry, self.public_copy_button, self.public_open_button = self._address_panel(
            addresses, 0, self.t("public_address"), "https://", self.copy_public, self.open_public
        )
        self.local_entry, self.local_copy_button, self.local_open_button = self._address_panel(
            addresses, 1, self.t("local_address"), "http://127.0.0.1:", self.copy_local, self.open_local
        )

        status_panel = self._panel(frame)
        status_panel.grid(row=4, column=0, sticky="ew", pady=(0, 12))
        self._label(status_panel, self.t("status"), 16, "bold").grid(
            row=0, column=0, columnspan=4, sticky="w", padx=16, pady=(12, 8)
        )
        status_grid = ctk.CTkFrame(status_panel, fg_color="transparent")
        status_grid.grid(row=1, column=0, sticky="ew", padx=10, pady=(0, 12))
        for col in range(4):
            status_grid.grid_columnconfigure(col, weight=1)
        self.status_values: dict[str, ctk.CTkLabel] = {}
        for col, (key, label_key, initial) in enumerate((
            ("provider", "provider", self.t("cloudflare")),
            ("port", "port", "—"),
            ("type", "site_type", "Static HTML/CSS/JS"),
            ("access", "access_mode", self.t("read_only")),
        )):
            box = self._panel(status_grid, fg_color=self.colors["panel_alt"], corner_radius=10)
            box.grid(row=0, column=col, sticky="ew", padx=5)
            self._label(box, self.t(label_key), 11, color=self.colors["muted"]).pack(anchor="w", padx=10, pady=(8, 0))
            value = self._label(box, initial, 12, "bold")
            value.pack(anchor="w", padx=10, pady=(1, 8))
            self.status_values[key] = value
        self.status_values["duration"] = self._label(status_grid, "00:00:00", 12, color=self.colors["muted"])
        self.status_values["requests"] = self._label(status_grid, "0", 12, color=self.colors["muted"])
        self.status_values["duration"].grid(row=1, column=0, sticky="w", padx=10, pady=(8, 0))
        self.status_values["requests"].grid(row=1, column=1, sticky="w", padx=10, pady=(8, 0))
        self._label(status_grid, self.t("duration") + ":", 11, color=self.colors["muted"]).grid(
            row=1, column=0, sticky="w", padx=(10, 95), pady=(8, 0)
        )
        self._label(status_grid, self.t("requests") + ":", 11, color=self.colors["muted"]).grid(
            row=1, column=1, sticky="w", padx=(10, 100), pady=(8, 0)
        )

        activity_panel = self._panel(frame)
        activity_panel.grid(row=5, column=0, sticky="ew", pady=(0, 12))
        activity_panel.grid_columnconfigure(0, weight=1)
        self._label(activity_panel, self.t("activity"), 16, "bold").grid(
            row=0, column=0, sticky="w", padx=16, pady=(12, 6)
        )
        self.home_activity = ctk.CTkTextbox(
            activity_panel, height=115, corner_radius=10,
            fg_color=self.colors["entry"], border_color=self.colors["border"],
            text_color=self.colors["text"], font=("Consolas", 12), wrap="word",
        )
        self.home_activity.grid(row=1, column=0, sticky="ew", padx=12, pady=(0, 12))
        self.home_activity.configure(state="disabled")
        self._label(frame, self.t("tunnel_notice") + "\n" + self.t("security_warning"),
                    11, color=self.colors["muted"], wraplength=900).grid(
            row=6, column=0, sticky="ew", padx=8, pady=(0, 10)
        )
        self._refresh_home()


    def _address_panel(
        self,
        parent: Any,
        column: int,
        title: str,
        placeholder: str,
        copy_command: Callable[[], None],
        open_command: Callable[[], None],
    ) -> tuple[ctk.CTkEntry, ctk.CTkButton, ctk.CTkButton]:
        panel = self._panel(parent)
        panel.grid(row=0, column=column, sticky="nsew", padx=(0, 6) if column == 0 else (6, 0))
        panel.grid_columnconfigure(0, weight=1)
        title_label = self._label(panel, title, 15, "bold")
        title_label.grid(row=0, column=0, columnspan=3, sticky="w", padx=13, pady=(12, 6))
        if title == self.t("public_address"):
            self.public_address_title_label = title_label
        value = tk.StringVar(value="")
        entry = self._entry(panel, value, placeholder_text=placeholder)
        entry.configure(state="readonly")
        entry.grid(row=1, column=0, sticky="ew", padx=(12, 6), pady=(0, 12))
        copy = self._button(panel, self.t("copy"), copy_command, width=80)
        copy.grid(row=1, column=1, padx=4, pady=(0, 12))
        open_btn = self._button(panel, self.t("open"), open_command, width=80)
        open_btn.grid(row=1, column=2, padx=(4, 12), pady=(0, 12))
        return entry, copy, open_btn


    @staticmethod
    def _set_entry(entry: ctk.CTkEntry, value: str) -> None:
        entry.configure(state="normal")
        entry.delete(0, "end")
        entry.insert(0, value)
        entry.configure(state="readonly")


    def _status_text(self, status: str) -> str:
        key = {
            "OFFLINE": "offline", "STARTING": "starting", "CONNECTING": "connecting",
            "VERIFYING": "verifying",
            "ONLINE": "online", "RECONNECTING": "reconnecting", "STOPPING": "stopping",
            "ERROR": "error",
        }.get(status, "offline")
        return f"●  {self.t(key).upper()}"


    def _status_color(self, status: str) -> str:
        palette_key = self.STATUS_COLORS.get(status, "muted")
        return self.colors[palette_key]


    def _selected_site(self) -> dict[str, Any] | None:
        site = self.store.get(self.selected_site_id) if self.selected_site_id else None
        if site:
            return site
        if self.selected_folder:
            for candidate in self.store.snapshot():
                try:
                    if os.path.normcase(str(Path(candidate["path"]).resolve())) == os.path.normcase(
                        str(Path(self.selected_folder).resolve())
                    ):
                        self.selected_site_id = candidate["id"]
                        return candidate
                except OSError:
                    pass
        return None


    def _refresh_home(self) -> None:
        if self.current_page != "home" or not hasattr(self, "home_status"):
            return
        site = self._selected_site()
        if site:
            self.selected_folder = site["path"]
            self.home_path_var.set(site["path"])
            runtime = next((item for item in self.sites.snapshot() if item["id"] == site["id"]), site)
            status = runtime.get("status", "OFFLINE")
            self.home_status.configure(text=self._status_text(status), text_color=self._status_color(status))
            if hasattr(self, "public_address_title_label"):
                address_title = self.t("public_address")
                if status != "ONLINE" and runtime.get("public_url"):
                    address_title += f" · {self.t('unverified')}"
                self.public_address_title_label.configure(text=address_title)
            active = status in ACTIVE_STATUSES
            self.home_start_button.configure(state="disabled" if active else "normal")
            self.home_stop_button.configure(state="normal" if active else "disabled")
            self.home_choose_button.configure(state="disabled" if active else "normal")
            self.home_path_entry.configure(state="disabled" if active else "normal")
            provider_id = str(runtime.get("provider") or DEFAULT_PROVIDER_ID)
            self.home_provider_var.set(self._provider_title(provider_id))
            self.home_provider_details.configure(text=self._provider_description(provider_id))
            self.home_provider_menu.configure(state="disabled" if active else "normal")
            self._set_entry(self.public_entry, runtime.get("public_url", ""))
            self._set_entry(self.local_entry, runtime.get("local_url", ""))
            self.public_copy_button.configure(state="normal" if runtime.get("public_url") else "disabled")
            self.public_open_button.configure(state="normal" if runtime.get("public_url") else "disabled")
            self.local_copy_button.configure(state="normal" if runtime.get("local_url") else "disabled")
            self.local_open_button.configure(state="normal" if runtime.get("local_url") else "disabled")
            self.status_values["port"].configure(text=str(runtime.get("port") or "—"))
            self.status_values["provider"].configure(text=self._provider_title(provider_id))
            self.status_values["type"].configure(text="Static HTML/CSS/JS")
            self.status_values["access"].configure(text=self.t("read_only"))
            seconds = int(runtime.get("uptime_seconds", 0))
            self.status_values["duration"].configure(
                text=f"{self.t('duration')}: {seconds // 3600:02}:{seconds % 3600 // 60:02}:{seconds % 60:02}"
            )
            self.status_values["requests"].configure(text=f"{self.t('requests')}: {runtime.get('requests', 0)}")
        else:
            self.home_status.configure(text=self._status_text("OFFLINE"), text_color=self.colors["muted"])
            if hasattr(self, "public_address_title_label"):
                self.public_address_title_label.configure(text=self.t("public_address"))
            self.home_start_button.configure(state="normal")
            self.home_stop_button.configure(state="disabled")
            self.home_choose_button.configure(state="normal")
            self.home_path_entry.configure(state="normal")
            provider_id = str(getattr(self, "pending_provider_id", self.settings.get("default_provider", DEFAULT_PROVIDER_ID)))
            if provider_id not in self.home_provider_ids:
                provider_id = DEFAULT_PROVIDER_ID
            self.home_provider_var.set(self._provider_title(provider_id))
            self.home_provider_details.configure(text=self._provider_description(provider_id))
            self.home_provider_menu.configure(state="normal")
            self._set_entry(self.public_entry, "")
            self._set_entry(self.local_entry, "")
            for button in (self.public_copy_button, self.public_open_button, self.local_copy_button, self.local_open_button):
                button.configure(state="disabled")
            self.status_values["port"].configure(text="—")
            self.status_values["duration"].configure(text=f"{self.t('duration')}: 00:00:00")
            self.status_values["requests"].configure(text=f"{self.t('requests')}: 0")
        if hasattr(self, "home_activity"):
            self._refresh_home_activity()


    def _refresh_home_activity(self) -> None:
        records = self.logs.snapshot()
        if self.selected_site_id:
            selected = self.store.get(self.selected_site_id)
            selected_name = selected.get("name") if selected else ""
            records = [record for record in records if record["site"] in (selected_name, "App")]
        records = records[-12:]
        self.home_activity.configure(state="normal")
        self.home_activity.delete("1.0", "end")
        for record in records:
            timestamp = record["timestamp"]
            try:
                time_label = datetime.fromisoformat(timestamp).strftime("%H:%M:%S")
            except ValueError:
                time_label = timestamp[-8:]
            self.home_activity.insert("end", f"[{time_label}] [{record['level']}] [{record['source']}] {record['message']}\n")
        self.home_activity.configure(state="disabled")
        if self.log_autoscroll:
            self.home_activity.see("end")


    def choose_home_folder(self) -> None:
        initial = self.home_path_var.get() or str(Path.home())
        selected = filedialog.askdirectory(title=self.t("browse"), initialdir=initial, mustexist=True)
        if selected:
            self.home_path_var.set(selected)
            self.selected_folder = selected
            self.selected_site_id = ""
            self.pending_provider_id = str(self.settings.get("default_provider", DEFAULT_PROVIDER_ID))
            self._refresh_home()


    def _on_home_path_edited(self, _event: Any = None) -> None:
        self.selected_folder = self.home_path_var.get().strip()
        site = self.store.get(self.selected_site_id) if self.selected_site_id else None
        if site and os.path.normcase(site["path"]) != os.path.normcase(self.selected_folder):
            self.selected_site_id = ""
            self.pending_provider_id = str(self.settings.get("default_provider", DEFAULT_PROVIDER_ID))
            if hasattr(self, "home_provider_var"):
                provider_id = self.pending_provider_id if self.pending_provider_id in self.home_provider_ids else DEFAULT_PROVIDER_ID
                self.home_provider_var.set(self._provider_title(provider_id))


    def _on_home_provider_change(self, label: str) -> None:
        provider_id = self.home_provider_label_to_id.get(label)
        if not provider_id:
            return
        self.pending_provider_id = provider_id
        site = self._selected_site()
        if site and site.get("status") not in ACTIVE_STATUSES:
            if not self.store.set_provider(site["id"], provider_id):
                self.home_provider_var.set(self._provider_title(str(site.get("provider") or DEFAULT_PROVIDER_ID)))
                return
            self._refresh_sites_page()
        self.home_provider_details.configure(text=self._provider_description(provider_id))


    def _get_or_add_home_site(self) -> dict[str, Any] | None:
        folder = self.home_path_var.get().strip()
        if not folder:
            messagebox.showwarning(self.t("nav_home"), self.t("select_folder"), parent=self)
            return None
        try:
            root = SecurityManager.validate_site_root(folder)
        except (ValueError, OSError, PermissionError) as exc:
            message = str(exc)
            if "index.html" in message:
                message = self.t("missing_index")
            elif "folder" in message.casefold() or "unavailable" in message.casefold():
                message = self.t("invalid_folder")
            messagebox.showwarning(self.t("nav_home"), message, parent=self)
            return None
        provider_id = str(getattr(self, "pending_provider_id", self.settings.get("default_provider", DEFAULT_PROVIDER_ID)))
        if provider_id not in self.home_provider_ids:
            provider_id = DEFAULT_PROVIDER_ID
        site, added = self.sites.add_site(root, provider_id=provider_id)
        self.selected_site_id = site["id"]
        self.selected_folder = site["path"]
        self.settings.update({"last_site_id": site["id"]})
        if added:
            self.logs.add("OK", site["name"], "Site", "Website folder is ready.")
        return site


    def _confirm_publication(self, site: dict[str, Any]) -> bool:
        if site.get("provider") == "serveo" and not site.get("serveo_privacy_acknowledged"):
            accepted = messagebox.askyesno(
                self._provider_title("serveo"), self.t("serveo_privacy_warning"), parent=self,
            )
            if not accepted:
                return False
            self.store.acknowledge_serveo_privacy(site["id"])
        if site.get("public_consent"):
            return True
        return bool(messagebox.askyesno(
            self.t("public_address"),
            self.t("public_warning") + "\n\n" + self.t("security_warning"),
            parent=self,
        ))


    def start_selected(self) -> None:
        site = self._get_or_add_home_site()
        if not site or not self._confirm_publication(site):
            return
        self.store.set_consent(site["id"])
        if not self.sites.start_site(site["id"]):
            return
        self._refresh_home()


    def stop_selected(self) -> None:
        site = self._selected_site()
        if site:
            self.sites.stop_site(site["id"])
            self._refresh_home()


    def _copy_text(self, value: str) -> None:
        if not value:
            return
        try:
            self.clipboard_clear()
            self.clipboard_append(value)
            self.update_idletasks()
            self._show_toast(self.t("copied"))
        except Exception:
            messagebox.showerror(self.t("nav_home"), self.t("copy_error"), parent=self)


    def copy_public(self) -> None:
        site = self._selected_site()
        self._copy_text(str(site.get("public_url", "")) if site else "")


    def copy_local(self) -> None:
        site = self._selected_site()
        self._copy_text(str(site.get("local_url", "")) if site else "")


    def open_public(self) -> None:
        site = self._selected_site()
        if site and site.get("public_url"):
            webbrowser.open(site["public_url"])


    def open_local(self) -> None:
        site = self._selected_site()
        if site and site.get("local_url"):
            webbrowser.open(site["local_url"])


    def _show_toast(self, message: str) -> None:
        if self.closing:
            return
        if self._toast_after:
            try:
                self.after_cancel(self._toast_after)
            except Exception:
                pass
        if not hasattr(self, "toast_label") or not self.toast_label.winfo_exists():
            self.toast_label = ctk.CTkLabel(
                self, text=message, fg_color=self.colors["accent"], text_color="#FFFFFF",
                corner_radius=10, font=self._font(13, "bold"), width=280, height=42,
            )
        self.toast_label.configure(text=message)
        self.toast_label.place(relx=0.985, rely=0.92, anchor="se")
        self._toast_after = self.after(2800, self.toast_label.place_forget)
