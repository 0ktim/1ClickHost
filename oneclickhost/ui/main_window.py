"""Main CustomTkinter window composed from page and tray mixins."""
from typing import Any, Callable
import customtkinter as ctk
import tkinter as tk
from PIL import Image
from oneclickhost.constants import (
    DEFAULT_PROVIDER_ID,
    LIVE_VERIFIED_PROVIDER_IDS,
    PROVIDER_IDS,
    PROVIDER_LABELS,
    PROVIDER_METADATA,
    SSH_PROVIDER_IDS,
)
from oneclickhost.paths import ASSETS_DIR
from oneclickhost.ui.components import github_icon_image, navigation_icon_image, open_creator_github
from oneclickhost.version import APP_AUTHOR, APP_DISPLAY_VERSION, APP_NAME
from oneclickhost.ui.pages.home import HomePageMixin
from oneclickhost.ui.pages.sites import SitesPageMixin
from oneclickhost.ui.pages.logs import LogsPageMixin
from oneclickhost.ui.pages.settings import SettingsPageMixin
from oneclickhost.ui.tray import TrayMixin

class OneClickHostApp(ctk.CTk, HomePageMixin, SitesPageMixin, LogsPageMixin, SettingsPageMixin, TrayMixin):
    PALETTES = {
        "dark": {
            "bg": "#080F1E", "sidebar": "#0B1426", "panel": "#121E32",
            "panel_alt": "#0E192B", "entry": "#0A1322", "border": "#30425E",
            "accent": "#1687FF", "hover": "#369AFF", "text": "#F1F5F9",
            "muted": "#94A3B8", "success": "#22C55E", "warning": "#F59E0B",
            "error": "#EF4444", "info": "#38BDF8", "disabled": "#334155",
        },
        "light": {
            "bg": "#EAF0F8", "sidebar": "#DDE7F4", "panel": "#FFFFFF",
            "panel_alt": "#F3F7FC", "entry": "#F8FAFC", "border": "#C1CDDC",
            "accent": "#0878E8", "hover": "#0066D0", "text": "#142033",
            "muted": "#53657D", "success": "#168A46", "warning": "#A66300",
            "error": "#C72C35", "info": "#087AB4", "disabled": "#A7B3C2",
        },
    }


    STATUS_COLORS = {
        "OFFLINE": "muted", "STARTING": "warning", "CONNECTING": "info", "VERIFYING": "info",
        "ONLINE": "success", "RECONNECTING": "warning", "STOPPING": "warning",
        "ERROR": "error",
    }


    def __init__(self, context: Any) -> None:
        super().__init__(fg_color="#080F1E")
        self.settings = context.settings
        self.translations = context.translations
        self.logs = context.logs
        self.store = context.store
        self.event_queue = context.event_queue
        self.sites = context.sites
        self.current_page = "home"
        self.selected_site_id = ""
        self.selected_folder = ""
        self.log_site_filter = ""
        self.log_level_filter = "ALL"
        self.log_provider_filter = ""
        self.log_search = ""
        self.log_autoscroll = True
        self.log_cleared_at = ""
        self.closing = False
        self.tray_icon: Any = None
        self._page_widgets: dict[str, Any] = {}
        self._sites_signature: tuple[Any, ...] | None = None
        self._toast_after: str | None = None
        self._brand_ctk_image: ctk.CTkImage | None = None
        self.colors: dict[str, str] = {}
        if self.settings.get("restore_last_site", True):
            remembered = self.settings.get("last_site_id", "")
            if self.store.get(remembered):
                self.selected_site_id = remembered
                selected = self.store.get(remembered)
                self.selected_folder = selected["path"] if selected else ""
        self._configure_appearance()
        self.title(f"{APP_NAME} — {APP_DISPLAY_VERSION}")
        self.geometry("1280x900")
        self.minsize(1000, 700)
        self.protocol("WM_DELETE_WINDOW", self.request_close)
        self.bind("<Unmap>", self._on_minimize, add="+")
        self._build_shell()
        self.after(100, self._process_events)
        self.after(1000, self._refresh_visible_page)

    def t(self, key: str) -> str:
        return self.translations.t(key)


    def _configure_appearance(self) -> None:
        theme = self.settings.get("theme", "dark")
        mode = "system" if theme == "system" else theme
        ctk.set_appearance_mode(mode)
        ctk.set_default_color_theme("blue")
        actual = ctk.get_appearance_mode().casefold()
        self.colors = self.PALETTES["light" if actual == "light" else "dark"].copy()
        self.configure(fg_color=self.colors["bg"])


    def _font(self, size: int = 14, weight: str = "normal") -> tuple[str, int, str]:
        return ("Segoe UI", size, weight)


    def _panel(self, parent: Any, **kwargs: Any) -> ctk.CTkFrame:
        options = {
            "fg_color": self.colors["panel"],
            "border_color": self.colors["border"],
            "border_width": 1,
            "corner_radius": 15,
        }
        options.update(kwargs)
        return ctk.CTkFrame(parent, **options)


    def _button(
        self,
        parent: Any,
        text: str,
        command: Callable[[], None] | None = None,
        primary: bool = False,
        width: int | None = None,
        height: int = 38,
        **kwargs: Any,
    ) -> ctk.CTkButton:
        options: dict[str, Any] = {
            "text": text,
            "command": command,
            "height": height,
            "corner_radius": 10,
            "font": self._font(13, "bold" if primary else "normal"),
            "fg_color": self.colors["accent"] if primary else self.colors["panel_alt"],
            "hover_color": self.colors["hover"] if primary else self.colors["border"],
            "text_color": "#FFFFFF" if primary or self.colors["text"] == "#F1F5F9" else self.colors["text"],
            "text_color_disabled": "#DCE8F7" if self.colors["text"] == "#F1F5F9" else "#475569",
            "border_width": 1 if not primary else 0,
            "border_color": self.colors["border"],
        }
        if width is not None:
            options["width"] = width
        options.update(kwargs)
        return ctk.CTkButton(parent, **options)


    def _label(
        self,
        parent: Any,
        text: str,
        size: int = 14,
        weight: str = "normal",
        color: str | None = None,
        **kwargs: Any,
    ) -> ctk.CTkLabel:
        return ctk.CTkLabel(
            parent, text=text, font=self._font(size, weight),
            text_color=color or self.colors["text"], anchor="w", **kwargs,
        )


    def _entry(self, parent: Any, variable: tk.Variable | None = None, **kwargs: Any) -> ctk.CTkEntry:
        options: dict[str, Any] = {
            "height": 36, "corner_radius": 8, "font": self._font(13),
            "fg_color": self.colors["entry"], "border_color": self.colors["border"],
            "text_color": self.colors["text"], "placeholder_text_color": self.colors["muted"],
        }
        if variable is not None:
            options["textvariable"] = variable
        options.update(kwargs)
        return ctk.CTkEntry(parent, **options)


    def _build_shell(self) -> None:
        for child in self.winfo_children():
            child.destroy()
        self.grid_columnconfigure(0, weight=1)
        self.grid_rowconfigure(1, weight=1)

        header = ctk.CTkFrame(self, fg_color=self.colors["sidebar"], corner_radius=0, height=88)
        header.grid(row=0, column=0, sticky="ew")
        header.grid_propagate(False)
        header.grid_columnconfigure(1, weight=1)
        if self._brand_ctk_image is None and Image is not None:
            try:
                with Image.open(ASSETS_DIR / "1clickhost-logo.png") as source_image:
                    logo_bitmap = source_image.copy()
                self._brand_ctk_image = ctk.CTkImage(
                    light_image=logo_bitmap, dark_image=logo_bitmap, size=(68, 68),
                )
            except (OSError, ValueError):
                self._brand_ctk_image = None
        if self._brand_ctk_image is not None:
            logo = ctk.CTkLabel(
                header, text="", image=self._brand_ctk_image, fg_color="transparent",
            )
        else:
            logo = self._label(header, "☁", 38, "bold", self.colors["info"])
        logo.grid(row=0, column=0, rowspan=2, padx=(14, 12), pady=10)
        brand = self._label(header, APP_NAME, 23, "bold")
        brand.grid(row=0, column=1, sticky="sw", pady=(14, 0))
        tagline = self._label(header, self.t("subtitle"), 13, color=self.colors["muted"])
        tagline.grid(row=1, column=1, sticky="nw", pady=(0, 12))
        version = self._label(header, self.t("version"), 12, color=self.colors["muted"])
        version.grid(row=0, column=2, rowspan=2, padx=24)
        separator = ctk.CTkFrame(self, fg_color=self.colors["border"], height=1, corner_radius=0)
        separator.grid(row=0, column=0, sticky="sew")

        main = ctk.CTkFrame(self, fg_color="transparent", corner_radius=0)
        main.grid(row=1, column=0, sticky="nsew")
        main.grid_columnconfigure(1, weight=1)
        main.grid_rowconfigure(0, weight=1)

        sidebar = ctk.CTkFrame(main, fg_color=self.colors["sidebar"], corner_radius=0, width=215)
        sidebar.grid(row=0, column=0, sticky="nsw")
        sidebar.grid_propagate(False)
        self.nav_buttons: dict[str, ctk.CTkButton] = {}
        self.nav_icon_images: dict[str, ctk.CTkImage] = {}
        for index, (page, label_key) in enumerate((
            ("home", "nav_home"),
            ("sites", "nav_sites"),
            ("logs", "nav_logs"),
            ("settings", "nav_settings"),
        )):
            active = page == self.current_page
            icon_image = navigation_icon_image(
                page, "#FFFFFF" if active else self.colors["text"], size=20,
            )
            button = self._button(
                sidebar, self.t(label_key),
                command=lambda chosen=page: self.show_page(chosen),
                width=190, height=46,
                image=icon_image, compound="left",
                fg_color=self.colors["accent"] if active else "transparent",
                hover_color=self.colors["panel_alt"],
                text_color="#FFFFFF" if active else self.colors["text"],
                border_width=0, anchor="w",
            )
            button.grid(row=index, column=0, padx=12, pady=(14 if index == 0 else 4, 2), sticky="ew")
            button._navigation_icon_image = icon_image
            self.nav_buttons[page] = button
            self.nav_icon_images[page] = icon_image
        sidebar.grid_columnconfigure(0, weight=1)

        self.content = ctk.CTkFrame(main, fg_color=self.colors["bg"], corner_radius=0)
        self.content.grid(row=0, column=1, sticky="nsew")
        self.content.grid_columnconfigure(0, weight=1)
        self.content.grid_rowconfigure(0, weight=1)

        footer = ctk.CTkFrame(self, fg_color=self.colors["sidebar"], corner_radius=0, height=39)
        footer.grid(row=2, column=0, sticky="ew")
        footer.grid_propagate(False)
        footer_tagline = self._label(footer, f"☁   {self.t('tagline')}", 12, color=self.colors["muted"])
        footer_tagline.place(relx=0.5, rely=0.5, anchor="center")

        creator_default = "#94A3B8" if self.colors["text"] == "#F1F5F9" else "#64748B"
        creator_link = ctk.CTkFrame(footer, fg_color="transparent", cursor="hand2")
        creator_link.place(relx=1.0, x=-18, rely=0.5, anchor="e")
        footer_icon_image = github_icon_image(creator_default, 16)
        footer_icon = ctk.CTkLabel(
            creator_link, text="", image=footer_icon_image, fg_color="transparent", cursor="hand2",
        )
        footer_icon._github_icon_image = footer_icon_image
        footer_icon.pack(side="left", padx=(0, 5), pady=7)
        creator_label = self._label(
            creator_link, f"Created by {APP_AUTHOR}", 11, color=creator_default, cursor="hand2",
        )
        creator_label.pack(side="left", pady=7)

        def set_creator_hover(active: bool) -> None:
            color = "#60A5FA" if active else creator_default
            creator_label.configure(text_color=color)
            image = github_icon_image(color, 16)
            footer_icon.configure(image=image)
            footer_icon._github_icon_image = image

        for widget in (creator_link, footer_icon, creator_label):
            widget.bind("<Enter>", lambda _event: set_creator_hover(True), add="+")
            widget.bind("<Leave>", lambda _event: set_creator_hover(False), add="+")
            widget.bind("<Button-1>", lambda _event: open_creator_github(), add="+")
        line = ctk.CTkFrame(self, fg_color=self.colors["border"], height=1, corner_radius=0)
        line.grid(row=2, column=0, sticky="new")

        self._render_current_page()
        self._update_navigation()


    def _update_navigation(self) -> None:
        for page, button in self.nav_buttons.items():
            active = page == self.current_page
            color = "#FFFFFF" if active else self.colors["text"]
            icon_image = navigation_icon_image(page, color, size=20)
            button.configure(
                fg_color=self.colors["accent"] if active else "transparent",
                text_color=color,
                image=icon_image,
            )
            button._navigation_icon_image = icon_image
            self.nav_icon_images[page] = icon_image


    def show_page(self, page: str) -> None:
        if page not in ("home", "sites", "logs", "settings"):
            return
        self.current_page = page
        self._update_navigation()
        self._render_current_page()


    def _render_current_page(self) -> None:
        for child in self.content.winfo_children():
            child.destroy()
        self._page_widgets = {}
        renderer = {
            "home": self._build_home,
            "sites": self._build_sites,
            "logs": self._build_logs,
            "settings": self._build_settings,
        }[self.current_page]
        renderer()


    def _title_block(self, parent: Any, title: str, subtitle: str, icon: str | None) -> ctk.CTkFrame:
        block = self._panel(parent, fg_color=self.colors["panel"])
        text_column = 0
        if icon:
            block.grid_columnconfigure(1, weight=1)
            badge = self._label(block, icon, 28, "bold", self.colors["info"])
            badge.grid(row=0, column=0, rowspan=2, padx=(18, 14), pady=13)
            text_column = 1
        else:
            block.grid_columnconfigure(0, weight=1)
        self._label(block, title, 20, "bold").grid(
            row=0, column=text_column, sticky="sw", padx=(18, 0) if not icon else 0, pady=(13, 0)
        )
        self._label(block, subtitle, 13, color=self.colors["muted"]).grid(
            row=1, column=text_column, sticky="nw", padx=(18, 0) if not icon else 0, pady=(0, 13)
        )
        return block


    def _available_provider_ids(self) -> list[str]:
        # A provider is a user-facing choice only after its anonymous public
        # mode has passed a controlled live test in this build.
        available = [provider_id for provider_id in PROVIDER_IDS if provider_id in LIVE_VERIFIED_PROVIDER_IDS]
        return available or [DEFAULT_PROVIDER_ID]


    def _provider_title(self, provider_id: str) -> str:
        return PROVIDER_LABELS.get(provider_id, f"Unknown provider ({provider_id})")


    def _provider_description(self, provider_id: str) -> str:
        if provider_id not in LIVE_VERIFIED_PROVIDER_IDS:
            return self.t("provider_unverified")
        limits = PROVIDER_METADATA.get(provider_id, {}).get("limits", {})
        client = "Windows OpenSSH Client" if provider_id in SSH_PROVIDER_IDS else "cloudflared.exe"
        pieces = [self.t("anonymous_free"), self.t("registration_no"), f"Client: {client}"]
        if provider_id != "cloudflare":
            pieces.append(self.t("temporary_address"))
        if limits.get("max_session_seconds"):
            if provider_id == "pinggy":
                pieces.append(f"Free session: up to {int(limits['max_session_seconds']) // 60} min")
            else:
                pieces.append(f"Session limit: {int(limits['max_session_seconds']) // 60} min")
        if limits.get("browser_interstitial"):
            pieces.append("Browser warning page may appear")
        if limits.get("exposes_client_ip"):
            pieces.append("May expose client public IP")
        return " · ".join(pieces)
