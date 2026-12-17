"""UI page and event handlers."""
from __future__ import annotations
import tkinter as tk
from typing import Any
import customtkinter as ctk
from tkinter import filedialog, messagebox
from oneclickhost.constants import LIVE_VERIFIED_PROVIDER_IDS, PROVIDER_IDS, PROVIDER_LABELS
from oneclickhost.core.utils import display_time
from oneclickhost.paths import LOG_DIR

class LogsPageMixin:
    def _build_logs(self) -> None:
        frame = ctk.CTkFrame(self.content, fg_color="transparent")
        frame.grid(row=0, column=0, sticky="nsew", padx=20, pady=16)
        frame.grid_columnconfigure(0, weight=1)
        frame.grid_rowconfigure(2, weight=1)

        header = self._panel(frame)
        header.grid(row=0, column=0, sticky="ew", pady=(0, 10))
        header.grid_columnconfigure(1, weight=1)
        self._label(header, "▤", 31, "bold", self.colors["info"]).grid(row=0, column=0, rowspan=2, padx=17)
        self._label(header, self.t("logs_title"), 20, "bold").grid(row=0, column=1, sticky="sw", pady=(12, 0))
        self._label(header, self.t("logs_subtitle"), 13, color=self.colors["muted"]).grid(
            row=1, column=1, sticky="nw", pady=(0, 12)
        )
        metrics = ctk.CTkFrame(header, fg_color="transparent")
        metrics.grid(row=0, column=2, rowspan=2, padx=14, pady=10)
        self.logs_ok = self._label(metrics, "✓  0", 13, "bold", self.colors["success"])
        self.logs_ok.grid(row=0, column=0, padx=4)
        self.logs_warnings = self._label(metrics, f"⚠  {self.t('warnings')}: 0", 12, "bold", self.colors["warning"])
        self.logs_warnings.grid(row=0, column=1, padx=4)
        self.logs_errors = self._label(metrics, f"✕  {self.t('errors')}: 0", 12, "bold", self.colors["error"])
        self.logs_errors.grid(row=0, column=2, padx=4)
        self._label(metrics, f"●  {self.t('live_monitoring')}: ON", 11, color=self.colors["success"]).grid(
            row=1, column=0, columnspan=3, sticky="e", pady=(7, 0)
        )

        controls = self._panel(frame)
        controls.grid(row=1, column=0, sticky="ew", pady=(0, 10))
        controls.grid_columnconfigure(3, weight=1)
        sites = self.store.snapshot()
        self.log_site_options = {self.t("all_sites"): ""}
        for site in sites:
            self.log_site_options[f"{site['name']} · {site['id'][:6]}"] = site["id"]
        reverse_sites = {value: key for key, value in self.log_site_options.items()}
        selected_label = reverse_sites.get(self.log_site_filter, self.t("all_sites"))
        self.log_site_var = tk.StringVar(value=selected_label)
        self.log_site_menu = ctk.CTkOptionMenu(
            controls, variable=self.log_site_var, values=list(self.log_site_options),
            command=self._on_log_site_filter, width=175, height=35,
        )
        self.log_site_menu.grid(row=0, column=0, padx=(12, 6), pady=10)
        levels = [self.t("all_levels"), "INFO", "OK", "WARNING", "ERROR"]
        level_initial = self.log_level_filter if self.log_level_filter in levels else self.t("all_levels")
        self.log_level_var = tk.StringVar(value=level_initial)
        self.log_level_menu = ctk.CTkOptionMenu(
            controls, variable=self.log_level_var, values=levels,
            command=self._on_log_level_filter, width=135, height=35,
        )
        self.log_level_menu.grid(row=0, column=1, padx=6, pady=10)
        provider_values = [self.t("all_providers")] + [
            PROVIDER_LABELS[provider_id]
            for provider_id in PROVIDER_IDS
            if provider_id in LIVE_VERIFIED_PROVIDER_IDS
        ]
        provider_labels = {
            self.t("all_providers"): "",
            **{
                PROVIDER_LABELS[provider_id]: provider_id
                for provider_id in PROVIDER_IDS
                if provider_id in LIVE_VERIFIED_PROVIDER_IDS
            },
        }
        self.log_provider_options = provider_labels
        provider_initial = next(
            (label for label, provider_id in provider_labels.items() if provider_id == self.log_provider_filter),
            self.t("all_providers"),
        )
        self.log_provider_var = tk.StringVar(value=provider_initial)
        self.log_provider_menu = ctk.CTkOptionMenu(
            controls, variable=self.log_provider_var, values=provider_values,
            command=self._on_log_provider_filter, width=145, height=35,
        )
        self.log_provider_menu.grid(row=0, column=2, padx=6, pady=10)
        self.log_search_var = tk.StringVar(value=self.log_search)
        self.log_search_entry = self._entry(controls, self.log_search_var, placeholder_text=self.t("search"))
        self.log_search_entry.grid(row=0, column=3, sticky="ew", padx=6, pady=10)
        self.log_search_entry.bind("<KeyRelease>", self._on_log_search)
        self.auto_scroll_var = tk.BooleanVar(value=self.log_autoscroll)
        ctk.CTkSwitch(
            controls, text=self.t("auto_scroll"), variable=self.auto_scroll_var,
            command=self._toggle_log_scroll, font=self._font(11),
        ).grid(row=0, column=4, padx=8, pady=10)
        self._button(controls, self.t("clear"), self.clear_log_view, width=85).grid(row=0, column=5, padx=4, pady=10)
        self._button(controls, self.t("copy_logs"), self.copy_logs, width=100).grid(row=0, column=6, padx=4, pady=10)
        self._button(controls, self.t("export"), self.export_logs, width=85).grid(row=0, column=7, padx=4, pady=10)
        self._button(controls, "📂", lambda: self._open_folder(str(LOG_DIR)), width=42).grid(
            row=0, column=8, padx=(4, 10), pady=10
        )

        log_panel = self._panel(frame)
        log_panel.grid(row=2, column=0, sticky="nsew")
        log_panel.grid_columnconfigure(0, weight=1)
        log_panel.grid_rowconfigure(0, weight=1)
        self.log_text = ctk.CTkTextbox(
            log_panel, corner_radius=10, fg_color=self.colors["entry"],
            border_color=self.colors["border"], text_color=self.colors["text"],
            font=("Consolas", 12), wrap="none",
        )
        self.log_text.grid(row=0, column=0, sticky="nsew", padx=10, pady=10)
        text_widget = getattr(self.log_text, "_textbox", self.log_text)
        for level, color in (
            ("INFO", self.colors["info"]), ("OK", self.colors["success"]),
            ("WARNING", self.colors["warning"]), ("ERROR", self.colors["error"]),
        ):
            try:
                text_widget.tag_configure(level, foreground=color)
            except Exception:
                pass
        self.log_text.configure(state="disabled")
        self._render_logs()


    def _on_log_site_filter(self, display_value: str) -> None:
        self.log_site_filter = self.log_site_options.get(display_value, "")
        self._render_logs()


    def _on_log_level_filter(self, value: str) -> None:
        self.log_level_filter = "" if value == self.t("all_levels") else value
        self._render_logs()


    def _on_log_provider_filter(self, value: str) -> None:
        self.log_provider_filter = self.log_provider_options.get(value, "")
        self._render_logs()


    def _on_log_search(self, _event: Any = None) -> None:
        self.log_search = self.log_search_var.get().strip().casefold()
        self._render_logs()


    def _toggle_log_scroll(self) -> None:
        self.log_autoscroll = bool(self.auto_scroll_var.get())


    def _filtered_logs(self) -> list[dict[str, str]]:
        records = self.logs.snapshot()
        result = []
        for record in records:
            if self.log_cleared_at and record["timestamp"] <= self.log_cleared_at:
                continue
            site = self.store.get(self.log_site_filter) if self.log_site_filter else None
            if site and record["site"] not in (site["name"], "App"):
                continue
            if self.log_level_filter and record["level"] != self.log_level_filter:
                continue
            if self.log_provider_filter and record.get("provider", "") != self.log_provider_filter:
                continue
            searchable = " ".join(record.values()).casefold()
            if self.log_search and self.log_search not in searchable:
                continue
            result.append(record)
        return result


    def _render_logs(self) -> None:
        if not hasattr(self, "log_text") or not self.log_text.winfo_exists():
            return
        records = self._filtered_logs()
        warnings = sum(1 for record in records if record["level"] == "WARNING")
        errors = sum(1 for record in records if record["level"] == "ERROR")
        ok = sum(1 for record in records if record["level"] in ("OK", "INFO"))
        self.logs_ok.configure(text=f"✓  {ok}")
        self.logs_warnings.configure(text=f"⚠  {self.t('warnings')}: {warnings}")
        self.logs_errors.configure(text=f"✕  {self.t('errors')}: {errors}")
        self.log_text.configure(state="normal")
        self.log_text.delete("1.0", "end")
        text_widget = getattr(self.log_text, "_textbox", self.log_text)
        for record in records[-1200:]:
            timestamp = display_time(record["timestamp"])
            provider_id = record.get("provider", "")
            provider_label = PROVIDER_LABELS.get(provider_id, provider_id) if provider_id else ""
            provider_part = f" [{provider_label}]" if provider_label else ""
            line = (
                f"[{timestamp}] [{record['level']:<7}] "
                f"[{record['site']}]{provider_part} [{record['source']}] {record['message']}\n"
            )
            self.log_text.insert("end", line, record["level"])
        self.log_text.configure(state="disabled")
        if self.log_autoscroll:
            self.log_text.see("end")


    def clear_log_view(self) -> None:
        self.log_cleared_at = datetime.now().astimezone().isoformat(timespec="seconds")
        self._render_logs()


    def copy_logs(self) -> None:
        records = self._filtered_logs()
        content = "\n".join(
            f"[{display_time(record['timestamp'])}] [{record['level']}] [{record['site']}]"
            f"{(' [' + PROVIDER_LABELS.get(record.get('provider', ''), record.get('provider', '')) + ']') if record.get('provider') else ''}"
            f" [{record['source']}] {record['message']}"
            for record in records
        )
        if content:
            self._copy_text(content)


    def export_logs(self) -> None:
        records = self._filtered_logs()
        if not records:
            return
        path = filedialog.asksaveasfilename(
            title=self.t("export_logs_title"), defaultextension=".txt",
            filetypes=[("Text files", "*.txt"), ("All files", "*.*")],
            initialfile=f"1clickhost-logs-{datetime.now().strftime('%Y%m%d-%H%M%S')}.txt",
        )
        if not path:
            return
        try:
            with open(path, "w", encoding="utf-8", newline="\n") as handle:
                for record in records:
                    handle.write(
                        f"[{display_time(record['timestamp'])}] [{record['level']}] "
                        f"[{record['site']}] [{record['source']}] {record['message']}\n"
                    )
            self._show_toast(path)
        except OSError as exc:
            messagebox.showerror(self.t("export"), str(exc), parent=self)
