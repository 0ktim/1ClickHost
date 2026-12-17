"""UI page and event handlers."""
from __future__ import annotations
import os
import tkinter as tk
import webbrowser
from pathlib import Path
from typing import Any
import customtkinter as ctk
from tkinter import filedialog, messagebox
from oneclickhost.constants import DEFAULT_PROVIDER_ID
from oneclickhost.core.state_machine import ACTIVE_STATUSES
from oneclickhost.core.utils import display_time
from oneclickhost.server.file_security import SecurityManager

class SitesPageMixin:
    def _build_sites(self) -> None:
        self._sites_signature = None
        frame = ctk.CTkScrollableFrame(
            self.content, fg_color="transparent",
            scrollbar_button_color=self.colors["border"],
        )
        frame.grid(row=0, column=0, sticky="nsew", padx=20, pady=16)
        frame.grid_columnconfigure(0, weight=1)

        header = self._panel(frame)
        header.grid(row=0, column=0, sticky="ew", pady=(0, 12))
        header.grid_columnconfigure(1, weight=1)
        self._label(header, "▱", 30, "bold", self.colors["info"]).grid(row=0, column=0, rowspan=2, padx=16)
        self._label(header, self.t("websites_title"), 20, "bold").grid(row=0, column=1, sticky="sw", pady=(12, 0))
        self._label(header, self.t("websites_subtitle"), 13, color=self.colors["muted"]).grid(
            row=1, column=1, sticky="nw", pady=(0, 12)
        )
        actions = ctk.CTkFrame(header, fg_color="transparent")
        actions.grid(row=0, column=2, rowspan=2, padx=12)
        self._button(actions, self.t("add_site"), self.add_site_dialog, primary=True, width=125).grid(
            row=0, column=0, padx=4, pady=8
        )
        self._button(actions, self.t("start_all"), self.start_all_sites, width=120).grid(
            row=0, column=1, padx=4, pady=8
        )
        self._button(actions, self.t("stop_all"), self.sites.stop_all, width=105).grid(
            row=0, column=2, padx=4, pady=8
        )

        stats = ctk.CTkFrame(frame, fg_color="transparent")
        stats.grid(row=1, column=0, sticky="ew", pady=(0, 12))
        for column in (0, 1, 2, 3):
            stats.grid_columnconfigure(column, weight=1)
        self.site_stat_values: dict[str, ctk.CTkLabel] = {}
        stat_specs = (
            ("total", "total_sites", "info"),
            ("active", "active_sites", "success"),
            ("offline", "offline_sites", "muted"),
            ("starting", "starting_sites", "warning"),
        )
        for col, (key, label_key, color_key) in enumerate(stat_specs):
            tile = self._panel(stats, fg_color=self.colors["panel"], corner_radius=12)
            tile.grid(row=0, column=col, sticky="ew", padx=5)
            self._label(tile, self.t(label_key), 12, color=self.colors["muted"]).pack(
                anchor="w", padx=14, pady=(9, 1)
            )
            value = self._label(tile, "0", 21, "bold", self.colors[color_key])
            value.pack(anchor="w", padx=14, pady=(0, 9))
            self.site_stat_values[key] = value

        self.sites_list = ctk.CTkFrame(frame, fg_color="transparent")
        self.sites_list.grid(row=2, column=0, sticky="ew")
        self.sites_list.grid_columnconfigure(0, weight=1)
        self._refresh_sites_page()


    def add_site_dialog(self) -> None:
        selected = filedialog.askdirectory(
            title=self.t("browse"), initialdir=str(Path.home()), mustexist=True
        )
        if not selected:
            return
        try:
            root = SecurityManager.validate_site_root(selected)
            site, added = self.sites.add_site(root)
        except (ValueError, OSError, PermissionError) as exc:
            message = self.t("missing_index") if "index.html" in str(exc) else str(exc)
            messagebox.showwarning(self.t("add_site"), message, parent=self)
            return
        if not added:
            messagebox.showinfo(self.t("add_site"), f"{site['name']} — {site['path']}", parent=self)
        self._refresh_sites_page()


    def start_all_sites(self) -> None:
        for site in self.store.snapshot():
            if site.get("status") in ACTIVE_STATUSES:
                continue
            if self._confirm_publication(site):
                self.store.set_consent(site["id"])
                self.sites.start_site(site["id"])
        self._refresh_sites_page()


    def _refresh_sites_page(self) -> None:
        if self.current_page != "sites" or not hasattr(self, "sites_list"):
            return
        sites = self.sites.snapshot()
        online = sum(1 for site in sites if site.get("status") == "ONLINE")
        starting = sum(
            1 for site in sites
            if site.get("status") in {"STARTING", "CONNECTING", "VERIFYING", "RECONNECTING", "STOPPING"}
        )
        offline = sum(1 for site in sites if site.get("status") in {"OFFLINE", "ERROR"})
        for key, value in (
            ("total", len(sites)), ("active", online), ("offline", offline), ("starting", starting),
        ):
            self.site_stat_values[key].configure(text=str(value))
        signature = tuple(
            (site["id"], site["name"], site["path"], site.get("provider"), site.get("status"),
             site.get("port"), site.get("public_url"), site.get("local_url"), site.get("requests"),
             site.get("health_status"), site.get("health_failures"), site.get("health_check_at"))
            for site in sites
        )
        if signature == self._sites_signature:
            return
        self._sites_signature = signature
        for child in self.sites_list.winfo_children():
            child.destroy()
        if not sites:
            empty = self._panel(self.sites_list, fg_color=self.colors["panel_alt"])
            empty.grid(row=0, column=0, sticky="ew", pady=6)
            self._label(empty, self.t("no_sites"), 14, color=self.colors["muted"]).pack(padx=18, pady=24)
            return
        for index, site in enumerate(sites):
            self._site_card(site, index)


    def _site_card(self, site: dict[str, Any], row: int) -> None:
        site_id = site["id"]
        card = self._panel(self.sites_list, fg_color=self.colors["panel"], corner_radius=13)
        card.grid(row=row, column=0, sticky="ew", pady=5)
        card.grid_columnconfigure(0, weight=1)
        status = str(site.get("status", "OFFLINE"))
        heading = ctk.CTkFrame(card, fg_color="transparent")
        heading.grid(row=0, column=0, columnspan=2, sticky="ew", padx=12, pady=(8, 1))
        heading.grid_columnconfigure(1, weight=1)
        marker = self._label(heading, "●", 16, "bold", self._status_color(status))
        marker.grid(row=0, column=0, padx=(0, 6))
        name_button = self._button(
            heading, site["name"], lambda chosen=site_id: self.select_site(chosen),
            width=150, anchor="w", fg_color="transparent", hover_color=self.colors["panel_alt"],
            text_color=self.colors["text"], border_width=0,
        )
        name_button.grid(row=0, column=1, sticky="w")
        self._label(
            heading, self._status_text(status).replace("●  ", ""),
            12, "bold", self._status_color(status),
        ).grid(row=0, column=2, padx=(8, 4), sticky="e")
        provider_id = str(site.get("provider") or DEFAULT_PROVIDER_ID)
        self._label(card, f"{self.t('provider')}: {self._provider_title(provider_id)}   ·   {site['path']}", 11,
                    color=self.colors["muted"], wraplength=850).grid(
            row=1, column=0, columnspan=2, sticky="ew", padx=14, pady=(0, 4)
        )
        link = site.get("public_url") or "—"
        uptime = int(site.get("uptime_seconds", 0))
        uptime_text = f"{uptime // 3600:02}:{uptime % 3600 // 60:02}:{uptime % 60:02}"
        details = ctk.CTkFrame(card, fg_color=self.colors["panel_alt"], corner_radius=8)
        details.grid(row=2, column=0, columnspan=2, sticky="ew", padx=12, pady=(2, 6))
        details.grid_columnconfigure(0, weight=1)
        self._label(
            details, link, 11,
            color=self.colors["info"] if site.get("public_url") else self.colors["muted"],
            wraplength=650,
        ).grid(row=0, column=0, sticky="w", padx=9, pady=6)
        port_text = str(site.get("port") or "—")
        self._label(details, f"{self.t('port')}: {port_text}", 10, color=self.colors["muted"]).grid(
            row=0, column=1, padx=8, sticky="e"
        )
        self._label(details, f"{self.t('duration')}: {uptime_text}", 10, color=self.colors["muted"]).grid(
            row=0, column=2, padx=(4, 10), sticky="e"
        )
        if site.get("health_status"):
            failures = int(site.get("health_failures", 0) or 0)
            health_text = (
                f"{self.t('health_check')}: {self.t('health_pass')}"
                if site.get("health_status") == "PASS"
                else f"{self.t('health_check')}: {failures} {self.t('health_failures')}"
            )
            self._label(
                details, health_text, 10,
                color=self.colors["success"] if site.get("health_status") == "PASS" else self.colors["warning"],
            ).grid(row=1, column=0, columnspan=2, sticky="w", padx=9, pady=(0, 6))
            if site.get("health_check_at"):
                self._label(
                    details, display_time(site.get("health_check_at")), 10, color=self.colors["muted"],
                ).grid(row=1, column=2, sticky="e", padx=(4, 10), pady=(0, 6))
        actions = ctk.CTkFrame(card, fg_color="transparent")
        actions.grid(row=3, column=0, columnspan=2, sticky="w", padx=8, pady=(0, 8))
        active = status in ACTIVE_STATUSES
        self._button(
            actions, self.t("stop") if active else self.t("start"),
            lambda chosen=site_id, current=site: self._site_start_stop(chosen, current),
            primary=not active, width=82, height=30,
            state="normal",
        ).grid(row=0, column=0, padx=2, pady=2)
        self._button(actions, self.t("restart"), lambda chosen=site_id: self.sites.restart_site(chosen), width=88, height=30,
                     state="normal" if status == "ONLINE" else "disabled").grid(row=0, column=1, padx=2, pady=2)
        self._button(actions, self.t("copy"), lambda value=site.get("public_url", ""): self._copy_text(value),
                     width=78, height=30, state="normal" if site.get("public_url") else "disabled").grid(row=0, column=2, padx=2, pady=2)
        self._button(actions, self.t("open"), lambda value=site.get("public_url", ""): webbrowser.open(value) if value else None,
                     width=72, height=30, state="normal" if site.get("public_url") else "disabled").grid(row=0, column=3, padx=2, pady=2)
        self._button(actions, self.t("copy_local"), lambda value=site.get("local_url", ""): self._copy_text(value),
                     width=96, height=30, state="normal" if site.get("local_url") else "disabled").grid(row=0, column=4, padx=2, pady=2)
        self._button(actions, self.t("open_folder"), lambda path=site["path"]: self._open_folder(path),
                     width=78, height=30).grid(row=1, column=0, padx=2, pady=2)
        self._button(actions, self.t("rename"), lambda chosen=site_id, name=site["name"]: self.rename_site_dialog(chosen, name),
                     width=78, height=30).grid(row=1, column=1, padx=2, pady=2)
        self._button(actions, self.t("view_logs"), lambda chosen=site_id: self.show_site_logs(chosen),
                     width=78, height=30).grid(row=1, column=2, padx=2, pady=2)
        self._button(actions, self.t("remove"), lambda chosen=site_id: self.remove_site(chosen),
                     width=78, height=30, state="disabled" if active else "normal").grid(row=1, column=3, padx=2, pady=2)
        self._button(actions, self.t("open_local"), lambda value=site.get("local_url", ""): webbrowser.open(value) if value else None,
                     width=96, height=30, state="normal" if site.get("local_url") else "disabled").grid(row=1, column=4, padx=2, pady=2)


    def _site_start_stop(self, site_id: str, site: dict[str, Any]) -> None:
        if self.sites.is_active(site_id):
            self.sites.stop_site(site_id)
        elif self._confirm_publication(site):
            self.store.set_consent(site_id)
            self.sites.start_site(site_id)
        self._refresh_sites_page()


    def select_site(self, site_id: str) -> None:
        site = self.store.get(site_id)
        if not site:
            return
        self.selected_site_id = site_id
        self.selected_folder = site["path"]
        self.settings.update({"last_site_id": site_id})
        self.show_page("home")


    def rename_site_dialog(self, site_id: str, old_name: str) -> None:
        dialog = ctk.CTkInputDialog(text=self.t("site_name_prompt"), title=self.t("rename_title"))
        name = dialog.get_input()
        if name and self.sites.rename_site(site_id, name):
            self._refresh_sites_page()


    def remove_site(self, site_id: str) -> None:
        site = self.store.get(site_id)
        if not site:
            return
        if site.get("status") in ACTIVE_STATUSES:
            messagebox.showwarning(self.t("remove"), self.t("stop_all"), parent=self)
            return
        if not messagebox.askyesno(self.t("remove"), self.t("remove_confirm"), parent=self):
            return
        self.sites.remove_site(site_id)
        if self.selected_site_id == site_id:
            self.selected_site_id = ""
            self.selected_folder = ""
        self._refresh_sites_page()


    def _open_folder(self, folder: str) -> None:
        try:
            if hasattr(os, "startfile"):
                os.startfile(folder)
            else:
                webbrowser.open(Path(folder).as_uri())
        except OSError as exc:
            messagebox.showerror(self.t("open_folder"), str(exc), parent=self)


    def show_site_logs(self, site_id: str) -> None:
        self.log_site_filter = site_id
        self.show_page("logs")
