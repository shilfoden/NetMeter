"""Persian, RTL, dark-themed CustomTkinter interface for NetMeter."""

from __future__ import annotations

import logging
import os
import queue
import re
import threading
import time
import tkinter as tk
from tkinter import filedialog, messagebox
from typing import Any, Callable

import customtkinter as ctk

from . import __version__, config, icon, startup, theme, utils
from .charts import SpeedChart
from .monitor import Monitor, Snapshot
from .storage import UsageStore
from .tray import TrayIcon

log = logging.getLogger(__name__)

INTERVAL_LABELS = {
    "نیم ثانیه": 0.5,
    "۱ ثانیه": 1.0,
    "۲ ثانیه": 2.0,
    "۵ ثانیه": 5.0,
}
SCOPE_LABELS = {"امروز": "today", "این جلسه": "session"}
SCOPE_LABELS_REVERSE = {value: key for key, value in SCOPE_LABELS.items()}
APP_HINT = "داده‌ها فقط روی همین رایانه ذخیره می‌شوند"
_GEOMETRY_RE = re.compile(r"^(\d+)x(\d+)([+-]\d+)([+-]\d+)$")
CONTENT_UNITS = 774  # natural height of the live view in design units


def _work_area(widget) -> tuple[int, int, int, int]:
    """Desktop work area (excluding the taskbar) in physical pixels."""
    if os.name == "nt":
        try:
            import ctypes
            from ctypes import wintypes

            class _Rect(ctypes.Structure):
                _fields_ = [
                    ("left", wintypes.LONG),
                    ("top", wintypes.LONG),
                    ("right", wintypes.LONG),
                    ("bottom", wintypes.LONG),
                ]

            rect = _Rect()
            if ctypes.windll.user32.SystemParametersInfoW(
                0x0030, 0, ctypes.byref(rect), 0  # SPI_GETWORKAREA
            ):
                width = rect.right - rect.left
                height = rect.bottom - rect.top
                if width > 200 and height > 200:
                    return rect.left, rect.top, width, height
        except Exception:
            log.debug("Work-area query failed", exc_info=True)
    return 0, 0, widget.winfo_screenwidth(), widget.winfo_screenheight()


def _beep() -> None:
    try:
        import winsound

        winsound.MessageBeep(winsound.MB_ICONEXCLAMATION)
        time.sleep(0.25)
        winsound.MessageBeep(winsound.MB_ICONEXCLAMATION)
    except Exception:
        pass


class NetMeterApp(ctk.CTk):
    """Main window.  Owns the monitor, the store and the tray icon."""

    def __init__(
        self,
        settings: config.Settings,
        store: UsageStore,
        monitor: Monitor,
        demo: bool = False,
        start_minimized: bool = False,
        enable_tray: bool = True,
    ) -> None:
        ctk.set_appearance_mode("dark")
        ctk.set_default_color_theme("blue")
        super().__init__(fg_color=theme.BG)

        self.settings = settings
        self.store = store
        self.monitor = monitor
        self.demo = demo
        self._size_font = theme.pick_font(self)
        self.font = self._size_font

        self._ui_queue: "queue.Queue[Callable[[], Any]]" = queue.Queue()
        self._closing = False
        self._in_tray = False
        self._view = "live"
        self._last_chart_draw = 0.0
        self._last_store_save = time.monotonic()
        self._last_tray_title = 0.0
        self._last_history_refresh = 0.0
        self._tick_id: str | None = None
        self._settings_window: SettingsWindow | None = None
        self._alert_window: CapAlertDialog | None = None
        self._cap_alerted = False
        self._cap_alert_pending = False
        self._tray_hint_shown = False
        self._last_snapshot: Snapshot | None = None
        self._tray: TrayIcon | None = None
        self._tray_image = icon.build_icon(64)
        self._enable_tray = enable_tray
        self._start_minimized = start_minimized

        self._configure_window()
        self._apply_ui_scaling()
        self._build_ui()
        self._apply_geometry()
        self.protocol("WM_DELETE_WINDOW", self.on_close)
        self.bind("<Unmap>", self._on_unmap)

        self.after(150, self._start_tray)
        self._tick_id = self.after(250, self._tick)

        if start_minimized:
            self.after(400, self.hide_to_tray)
        else:
            self.after(120, self._reveal)

    # ------------------------------------------------------------------ window
    def _configure_window(self) -> None:
        self.title("نِت‌متر | مانیتور مصرف اینترنت")
        self.minsize(400, 640)
        self.resizable(True, True)
        try:
            ico = icon.ensure_ico(config.icon_path())
            self.iconbitmap(default=str(ico))
        except Exception as exc:
            log.debug("Window icon could not be set: %s", exc)
        self._logo_image = ctk.CTkImage(
            light_image=self._tray_image, dark_image=self._tray_image, size=(28, 28)
        )
        self.withdraw()

    def _apply_ui_scaling(self) -> None:
        """Shrink widget metrics slightly on short screens so nothing clips."""
        try:
            scale = float(self._get_window_scaling() or 1.0)
        except Exception:
            scale = 1.0
        _wx, _wy, work_w, work_h = _work_area(self)
        design_w = (work_w or self.winfo_screenwidth()) / scale
        design_h = (work_h or self.winfo_screenheight()) / scale
        self._design_screen = (design_w, design_h)
        factor = 1.0
        if design_h < CONTENT_UNITS + 40:
            factor = max(0.80, min(1.0, (design_h - 24) / CONTENT_UNITS))
        self._ui_factor = factor
        if factor < 0.985:
            ctk.set_widget_scaling(factor)

    def _apply_geometry(self) -> None:
        try:
            scale = float(self._get_window_scaling() or 1.0)
        except Exception:
            scale = 1.0
        design_w, design_h = getattr(self, "_design_screen", (1280.0, 800.0))
        work_x, work_y, work_w, work_h = _work_area(self)

        max_w = int(design_w - 16)
        max_h = int(design_h - 12)
        width = min(468, max_w)
        height = min(800, max_h)
        x = int((work_x + (work_w - width * scale) / 2) / scale)
        y = int((work_y + (work_h - height * scale) / 2) / scale)

        geometry = self.settings.geometry
        if geometry:
            match = _GEOMETRY_RE.match(geometry.strip())
            if match:
                saved_w, saved_h = int(match.group(1)), int(match.group(2))
                saved_x, saved_y = int(match.group(3)), int(match.group(4))
                width = min(max(400, saved_w), max_w)
                height = min(max(620, saved_h), max_h)
                x = min(
                    max(int(work_x / scale) + 4, saved_x),
                    int((work_x + work_w) / scale) - width - 4,
                )
                y = min(
                    max(int(work_y / scale) + 4, saved_y),
                    int((work_y + work_h) / scale) - height - 4,
                )
        self.geometry(f"{width}x{height}+{max(0, x)}+{max(0, y)}")

    def _reveal(self) -> None:
        if self._closing:
            return
        try:
            self.deiconify()
            self.lift()
        except tk.TclError:
            pass

    # --------------------------------------------------------------------- UI
    def _font(self, size: int, weight: str = "normal") -> tuple:
        return (self.font, size, weight)

    def _card(self, parent, **kwargs) -> ctk.CTkFrame:
        options = {
            "fg_color": theme.CARD,
            "corner_radius": 16,
            "border_width": 1,
            "border_color": theme.BORDER,
        }
        options.update(kwargs)
        return ctk.CTkFrame(parent, **options)

    def _label(
        self,
        parent,
        text: str = "",
        size: int = 11,
        weight: str = "normal",
        color: str = theme.TEXT,
        anchor: str = "e",
        **kwargs,
    ) -> ctk.CTkLabel:
        return ctk.CTkLabel(
            parent,
            text=text,
            font=self._font(size, weight),
            text_color=color,
            anchor=anchor,
            justify="right" if anchor == "e" else "left",
            **kwargs,
        )

    def _small_button(self, parent, text: str, command, width: int = 82, **kwargs):
        options = {
            "text": text,
            "command": command,
            "width": width,
            "height": 26,
            "corner_radius": 8,
            "font": self._font(10, "bold"),
            "fg_color": theme.CARD_ALT,
            "hover_color": theme.HOVER,
            "text_color": theme.TEXT_DIM,
            "border_width": 1,
            "border_color": theme.BORDER,
        }
        options.update(kwargs)
        return ctk.CTkButton(parent, **options)

    def _build_ui(self) -> None:
        self.grid_columnconfigure(0, weight=1)
        self.grid_rowconfigure(2, weight=1)

        # ---------------------------------------------------------- header
        header = ctk.CTkFrame(self, fg_color="transparent")
        header.grid(row=0, column=0, sticky="ew", padx=16, pady=(12, 0))
        header.grid_columnconfigure(1, weight=1)

        left = ctk.CTkFrame(header, fg_color="transparent")
        left.grid(row=0, column=0, sticky="w")
        ctk.CTkLabel(left, text="", image=self._logo_image, width=30).pack(
            side="left", padx=(0, 8)
        )
        self._small_button(
            left, "پنهان", self.hide_to_tray, width=52, height=28, font=self._font(10)
        ).pack(side="left", padx=(0, 6))
        self._small_button(
            left,
            "تنظیمات",
            self.open_settings,
            width=66,
            height=28,
            font=self._font(10),
            fg_color=theme.BORDER_SOFT,
        ).pack(side="left")

        title_box = ctk.CTkFrame(header, fg_color="transparent")
        title_box.grid(row=0, column=1, sticky="e")
        self._label(title_box, "نِت‌متر", 21, "bold", theme.TEXT).pack(anchor="e")
        self._label(
            title_box, "مانیتور مصرف اینترنت", 9, "normal", theme.TEXT_FAINT
        ).pack(anchor="e")

        # ------------------------------------------------------------- tabs
        self._tab = ctk.CTkSegmentedButton(
            self,
            values=["تاریخچه", "زنده"],
            command=self._on_tab,
            font=self._font(10, "bold"),
            height=30,
            corner_radius=9,
            border_width=2,
            fg_color=theme.CARD,
            selected_color=theme.HOVER,
            selected_hover_color=theme.HOVER,
            unselected_color=theme.CARD,
            unselected_hover_color=theme.HOVER,
            text_color=theme.TEXT_DIM,
        )
        self._tab.set("زنده")
        self._tab.grid(row=1, column=0, sticky="e", padx=16, pady=(10, 6))

        # ---------------------------------------------------------- content
        self._container = ctk.CTkFrame(self, fg_color="transparent")
        self._container.grid(row=2, column=0, sticky="nsew", padx=16)
        self._container.grid_rowconfigure(0, weight=1)
        self._container.grid_columnconfigure(0, weight=1)

        self._live = ctk.CTkFrame(self._container, fg_color="transparent")
        self._history = ctk.CTkFrame(self._container, fg_color="transparent")
        for frame in (self._live, self._history):
            frame.grid(row=0, column=0, sticky="nsew")

        self._build_live_view(self._live)
        self._build_history_view(self._history)
        self._live.tkraise()

        # ----------------------------------------------------------- footer
        footer = ctk.CTkFrame(self, fg_color="transparent")
        footer.grid(row=3, column=0, sticky="ew", padx=18, pady=(6, 10))
        footer.grid_columnconfigure(0, weight=1)
        self._uptime_label = self._label(
            footer, "مدت اجرا: ۰۰:۰۰:۰۰", 9, color=theme.TEXT_FAINT
        )
        self._uptime_label.grid(row=0, column=1, sticky="e")
        self._label(
            footer,
            f"{APP_HINT} · نسخه {utils.fa(__version__)}",
            9,
            color=theme.TEXT_FAINT,
            anchor="w",
        ).grid(row=0, column=0, sticky="w")

    # -------------------------------------------------------------- live view
    def _build_live_view(self, parent) -> None:
        parent.grid_columnconfigure(0, weight=1)
        parent.grid_rowconfigure(2, weight=1, minsize=145)

        self._build_status(parent).grid(row=0, column=0, sticky="ew")
        self._build_speeds(parent).grid(row=1, column=0, sticky="ew", pady=(8, 0))
        self._build_chart_card(parent).grid(row=2, column=0, sticky="nsew", pady=(8, 0))
        self._build_totals(parent).grid(row=3, column=0, sticky="ew", pady=(8, 0))
        self._build_cap_card(parent).grid(row=4, column=0, sticky="ew", pady=(8, 0))

    def _build_status(self, parent) -> ctk.CTkFrame:
        card = self._card(parent)
        card.grid_columnconfigure(0, weight=1)

        right = ctk.CTkFrame(card, fg_color="transparent")
        right.grid(row=0, column=1, sticky="e", padx=(10, 14), pady=10)
        line = ctk.CTkFrame(right, fg_color="transparent")
        line.pack(anchor="e")
        self._status_dot = ctk.CTkFrame(
            line, width=8, height=8, corner_radius=4, fg_color=theme.TEXT_FAINT
        )
        self._status_dot.pack(side="right", padx=(0, 7), pady=(0, 1))
        self._status_name = self._label(
            line, "در حال شناسایی…", 15, "bold", theme.TEXT
        )
        self._status_name.pack(side="right")
        self._status_sub = self._label(
            right, "کارت شبکه: —", 9, color=theme.TEXT_DIM
        )
        self._status_sub.pack(anchor="e", pady=(2, 0))

        left = ctk.CTkFrame(card, fg_color="transparent")
        left.grid(row=0, column=0, sticky="w", padx=(14, 10), pady=10)
        self._status_chip = ctk.CTkLabel(
            left,
            text="اتصال",
            width=58,
            height=22,
            corner_radius=7,
            fg_color=theme.CARD_ALT,
            text_color=theme.TEXT_FAINT,
            font=self._font(9, "bold"),
        )
        self._status_chip.pack(anchor="w")
        self._status_signal = self._label(left, "", 9, color=theme.TEXT_FAINT, anchor="w")
        self._status_signal.pack(anchor="w", pady=(3, 0))
        return card

    def _build_speeds(self, parent) -> ctk.CTkFrame:
        frame = ctk.CTkFrame(parent, fg_color="transparent")
        frame.grid_columnconfigure(0, weight=1, uniform="speeds")
        frame.grid_columnconfigure(1, weight=1, uniform="speeds")

        down_card, self._dl_val, self._dl_unit, self._dl_alt = self._speed_card(
            frame, "دانلود", "↓", theme.GREEN
        )
        down_card.grid(row=0, column=1, sticky="nsew", padx=(0, 4))

        up_card, self._up_val, self._up_unit, self._up_alt = self._speed_card(
            frame, "آپلود", "↑", theme.BLUE
        )
        up_card.grid(row=0, column=0, sticky="nsew", padx=(4, 0))
        return frame

    def _speed_card(self, parent, title: str, arrow: str, color: str):
        card = self._card(parent, height=96)
        top = ctk.CTkFrame(card, fg_color="transparent")
        top.pack(fill="x", padx=12, pady=(9, 0))
        top.grid_columnconfigure(0, weight=1)
        ctk.CTkLabel(
            top, text=title, font=self._font(10), text_color=theme.TEXT_DIM, anchor="e"
        ).grid(row=0, column=1, sticky="e")
        ctk.CTkLabel(
            top,
            text=arrow,
            font=self._font(13, "bold"),
            text_color=color,
            width=16,
        ).grid(row=0, column=0, sticky="w")

        value_line = ctk.CTkFrame(card, fg_color="transparent")
        value_line.pack(anchor="e", padx=12, pady=(1, 0))
        value = ctk.CTkLabel(
            value_line, text="۰", font=self._font(27, "bold"), text_color=theme.TEXT
        )
        value.pack(side="right", anchor="s")
        unit = ctk.CTkLabel(
            value_line,
            text="KB/s",
            font=self._font(9, "bold"),
            text_color=theme.TEXT_DIM,
        )
        unit.pack(side="right", anchor="s", padx=(3, 0), pady=(0, 5))
        alt = ctk.CTkLabel(
            card,
            text="۰٫۰۰ MB/s",
            font=self._font(9),
            text_color=theme.TEXT_FAINT,
            anchor="e",
        )
        alt.pack(anchor="e", padx=12, pady=(0, 8))
        return card, value, unit, alt

    def _build_chart_card(self, parent) -> ctk.CTkFrame:
        card = self._card(parent)
        card.grid_columnconfigure(0, weight=1)
        card.grid_rowconfigure(1, weight=1)

        head = ctk.CTkFrame(card, fg_color="transparent")
        head.grid(row=0, column=0, sticky="ew", padx=14, pady=(9, 0))
        head.grid_columnconfigure(0, weight=1)

        legend = ctk.CTkFrame(head, fg_color="transparent")
        legend.grid(row=0, column=0, sticky="w")
        self._legend_item(legend, theme.GREEN, "دانلود").pack(side="left", padx=(0, 8))
        self._legend_item(legend, theme.BLUE, "آپلود").pack(side="left")

        self._label(head, "نمودار زنده", 11, "bold").grid(
            row=0, column=1, sticky="e"
        )

        holder = ctk.CTkFrame(card, fg_color=theme.CARD)
        holder.grid(row=1, column=0, sticky="nsew", padx=5, pady=(2, 4))
        holder.grid_rowconfigure(0, weight=1)
        holder.grid_columnconfigure(0, weight=1)
        self.chart = SpeedChart(holder)
        self.chart.widget.grid(row=0, column=0, sticky="nsew")
        return card

    def _legend_item(self, parent, color: str, text: str) -> ctk.CTkFrame:
        item = ctk.CTkFrame(parent, fg_color="transparent")
        ctk.CTkFrame(item, width=7, height=7, corner_radius=4, fg_color=color).pack(
            side="right", padx=(0, 4)
        )
        ctk.CTkLabel(
            item, text=text, font=self._font(9), text_color=theme.TEXT_DIM
        ).pack(side="right")
        return item

    def _build_totals(self, parent) -> ctk.CTkFrame:
        grid = ctk.CTkFrame(parent, fg_color="transparent")
        for column in (0, 1):
            grid.grid_columnconfigure(column, weight=1, uniform="totals")

        self._stat_session_down = self._stat_card(
            grid, "دانلود این جلسه", theme.GREEN, 0, 1
        )
        self._stat_session_up = self._stat_card(
            grid, "آپلود این جلسه", theme.BLUE, 0, 0
        )
        self._stat_session_total = self._stat_card(
            grid, "مجموع این جلسه", theme.TEXT, 1, 1
        )
        self._stat_today = self._stat_card(
            grid, "مصرف امروز", theme.AMBER, 1, 0
        )
        return grid

    def _stat_card(self, parent, title: str, color: str, row: int, column: int):
        card = self._card(parent, corner_radius=12)
        card.grid(
            row=row,
            column=column,
            sticky="nsew",
            padx=(4, 0) if column == 0 else (0, 4),
            pady=(0, 4) if row == 0 else (4, 0),
        )
        self._label(card, title, 9, color=theme.TEXT_DIM).pack(
            anchor="e", padx=11, pady=(7, 0)
        )
        value = ctk.CTkLabel(
            card,
            text="۰ B",
            font=self._font(13, "bold"),
            text_color=color,
            anchor="e",
        )
        value.pack(anchor="e", padx=11, pady=(1, 7))
        return value

    def _build_cap_card(self, parent) -> ctk.CTkFrame:
        card = self._card(parent)
        head = ctk.CTkFrame(card, fg_color="transparent")
        head.pack(fill="x", padx=14, pady=(9, 0))
        self._label(head, "سقف مصرف", 10, "bold").pack(side="right")
        self._cap_chip = ctk.CTkLabel(
            head,
            text="امروز",
            width=52,
            height=18,
            corner_radius=6,
            fg_color=theme.CARD_ALT,
            text_color=theme.TEXT_FAINT,
            font=self._font(8, "bold"),
        )
        self._cap_chip.pack(side="right", padx=(6, 0))
        self._cap_pct = ctk.CTkLabel(
            head, text="—", font=self._font(13, "bold"), text_color=theme.TEXT_DIM
        )
        self._cap_pct.pack(side="left")

        self._cap_bar = ctk.CTkProgressBar(
            card,
            height=8,
            corner_radius=4,
            fg_color="#1a2431",
            progress_color=theme.GREEN,
        )
        self._cap_bar.set(0)
        self._cap_bar.pack(fill="x", padx=14, pady=(6, 0))

        footer_line = ctk.CTkFrame(card, fg_color="transparent")
        footer_line.pack(fill="x", padx=14, pady=(5, 9))
        self._cap_remain = self._label(
            footer_line, "سقفی تعیین نشده است", 9, color=theme.TEXT_DIM
        )
        self._cap_remain.pack(side="right")
        self._cap_total = self._label(
            footer_line, "از تنظیمات تعیین کنید", 9, color=theme.TEXT_FAINT
        )
        self._cap_total.pack(side="left")
        return card

    # ----------------------------------------------------------- history view
    def _build_history_view(self, parent) -> None:
        parent.grid_columnconfigure(0, weight=1)
        parent.grid_rowconfigure(3, weight=1)

        summary = ctk.CTkFrame(parent, fg_color="transparent")
        summary.grid(row=0, column=0, sticky="ew")
        for column in range(3):
            summary.grid_columnconfigure(column, weight=1, uniform="hist")
        self._hist_today = self._summary_card(summary, "امروز", 2)
        self._hist_week = self._summary_card(summary, "۷ روز اخیر", 1)
        self._hist_total = self._summary_card(summary, "مصرف کل", 0)

        actions = ctk.CTkFrame(parent, fg_color="transparent")
        actions.grid(row=1, column=0, sticky="ew", pady=(8, 4))
        actions.grid_columnconfigure(1, weight=1)
        self._small_button(actions, "خروجی CSV", self.export_csv, width=82).grid(
            row=0, column=0, sticky="w"
        )
        right_actions = ctk.CTkFrame(actions, fg_color="transparent")
        right_actions.grid(row=0, column=1, sticky="e")
        self._small_button(
            right_actions, "پاک کردن", self.clear_history, width=66
        ).pack(side="left", padx=(6, 0))
        self._small_button(
            right_actions, "به‌روزرسانی", self.refresh_history, width=82
        ).pack(side="left")

        header_line = ctk.CTkFrame(parent, fg_color="transparent")
        header_line.grid(row=2, column=0, sticky="ew", padx=6, pady=(2, 2))
        header_line.grid_columnconfigure(1, weight=1)
        self._label(header_line, "تاریخ", 9, color=theme.TEXT_FAINT).grid(
            row=0, column=2, sticky="e"
        )
        self._label(header_line, "دانلود / آپلود", 9, color=theme.TEXT_FAINT).grid(
            row=0, column=0, sticky="w"
        )

        self._history_list = ctk.CTkScrollableFrame(
            parent,
            fg_color="transparent",
            scrollbar_button_color=theme.BORDER,
            scrollbar_button_hover_color=theme.HOVER,
        )
        self._history_list.grid(row=3, column=0, sticky="nsew")
        self._history_list.grid_columnconfigure(0, weight=1)

    def _summary_card(self, parent, title: str, column: int):
        card = self._card(parent, corner_radius=12)
        card.grid(
            row=0,
            column=column,
            sticky="nsew",
            padx=(4, 0) if column < 2 else (0, 4),
        )
        self._label(card, title, 9, color=theme.TEXT_DIM).pack(
            anchor="e", padx=10, pady=(7, 0)
        )
        value = ctk.CTkLabel(
            card, text="۰ B", font=self._font(12, "bold"), text_color=theme.TEXT
        )
        value.pack(anchor="e", padx=10, pady=(0, 7))
        return value

    # --------------------------------------------------------------- settings
    def open_settings(self) -> None:
        if self._settings_window is not None and self._settings_window.winfo_exists():
            self._settings_window.lift()
            self._settings_window.focus_force()
            return
        try:
            self._settings_window = SettingsWindow(self)
        except Exception:
            log.exception("Could not open settings window")
            messagebox.showerror(
                "خطا", "باز کردن پنجره تنظیمات ممکن نشد.", parent=self
            )

    def apply_settings(self) -> None:
        self.monitor.set_interval(self.settings.interval)
        if self.settings.auto_nic:
            self.monitor.set_auto(True)
        else:
            self.monitor.set_nic(self.settings.nic, auto=False)
        self._cap_alerted = False
        self._cap_alert_pending = False
        self._update_ui()
        self._refresh_history()
        self.store.save()

    # --------------------------------------------------------------- tray/app
    def ui_call(self, callback: Callable[[], Any]) -> None:
        self._ui_queue.put(callback)

    def _drain_queue(self) -> None:
        while True:
            try:
                callback = self._ui_queue.get_nowait()
            except queue.Empty:
                return
            try:
                callback()
            except Exception:
                log.exception("Queued UI action failed")

    def _start_tray(self) -> None:
        if not self._enable_tray or self._closing:
            return
        tray = TrayIcon(self, self._tray_image)
        if tray.start():
            self._tray = tray
            tray.set_title("نِت‌متر | در حال نظارت")
        else:
            log.info("Continuing without a system tray icon")

    def hide_to_tray(self) -> None:
        if self._closing:
            return
        if not self._tray or not self._tray.available:
            try:
                self.iconify()
            except tk.TclError:
                pass
            return
        self._remember_geometry()
        self._in_tray = True
        try:
            self.withdraw()
        except tk.TclError:
            return
        if not self._tray_hint_shown:
            self._tray_hint_shown = True
            self._tray.notify(
                "برنامه در سینی سیستم اجرا می‌شود. برای باز کردن، روی آیکون کلیک کنید.",
                "نِت‌متر",
            )

    def show_window(self) -> None:
        if self._closing:
            return
        self._in_tray = False
        try:
            self.deiconify()
            self.state("normal")
            self.lift()
            self.focus_force()
        except tk.TclError:
            return
        self._last_chart_draw = 0.0
        if self._cap_alert_pending:
            self._cap_alert_pending = False
            snapshot = self.monitor.snapshot()
            self.after(300, lambda: self._show_cap_alert(snapshot))

    def _on_unmap(self, event) -> None:
        if event.widget is not self or self._closing:
            return
        if not self.settings.minimize_to_tray or self._in_tray:
            return
        self.after(80, self._maybe_hide_on_minimize)

    def _maybe_hide_on_minimize(self) -> None:
        if self._closing or self._in_tray:
            return
        try:
            iconic = self.state() == "iconic"
        except tk.TclError:
            return
        if iconic:
            self.hide_to_tray()

    def _remember_geometry(self) -> None:
        try:
            geometry = self.geometry()
        except tk.TclError:
            return
        match = _GEOMETRY_RE.match(geometry.strip())
        if match and int(match.group(1)) > 200 and int(match.group(2)) > 200:
            self.settings.geometry = geometry

    def on_close(self) -> None:
        if self._closing:
            return
        if self.settings.close_to_tray and self._tray and self._tray.available:
            self.hide_to_tray()
            return
        self.quit_app()

    def quit_app(self) -> None:
        if self._closing:
            return
        self._closing = True
        if self._tick_id:
            try:
                self.after_cancel(self._tick_id)
            except tk.TclError:
                pass
        self._remember_geometry()
        try:
            self.settings.save()
        except Exception:
            log.exception("Could not save settings on exit")
        try:
            self.monitor.stop()
        except Exception:
            log.exception("Could not stop monitor")
        try:
            self.store.save(force=True)
        except Exception:
            log.exception("Could not save usage history on exit")
        if self._tray:
            try:
                self._tray.stop()
            except Exception:
                log.exception("Could not stop tray icon")
        try:
            self.destroy()
        except tk.TclError:
            pass

    # ------------------------------------------------------------------ resets
    def reset_session(self, confirm: bool = True) -> None:
        if confirm and not messagebox.askyesno(
            "صفر کردن آمار",
            "آمار دانلود و آپلود این جلسه صفر شود؟",
            parent=self,
        ):
            return
        self.monitor.reset_session()
        self.store.save(force=True)
        self._cap_alerted = False
        self._cap_alert_pending = False
        self._update_ui()
        self._refresh_history()

    def reset_today(self, confirm: bool = True) -> None:
        if confirm and not messagebox.askyesno(
            "صفر کردن مصرف امروز",
            "مصرف ثبت‌شده برای امروز صفر شود؟",
            parent=self,
        ):
            return
        self.store.reset_today()
        self.store.save(force=True)
        self._cap_alerted = False
        self._cap_alert_pending = False
        self._update_ui()
        self._refresh_history()

    def clear_history(self) -> None:
        if not messagebox.askyesno(
            "پاک کردن تاریخچه",
            "تمام تاریخچه مصرف (همه روزها) پاک شود؟ این کار برگشت‌پذیر نیست.",
            parent=self,
        ):
            return
        self.store.clear()
        self.store.save(force=True)
        self._cap_alerted = False
        self._refresh_history(force=True)
        self._update_ui()

    def open_data_folder(self) -> None:
        try:
            os.startfile(str(config.data_dir()))  # type: ignore[attr-defined]
        except Exception as exc:
            log.warning("Could not open data folder: %s", exc)
            messagebox.showerror("خطا", "باز کردن پوشه داده ممکن نشد.", parent=self)

    def export_csv(self) -> None:
        default_name = f"netmeter-usage-{utils.today_key()}.csv"
        try:
            path = filedialog.asksaveasfilename(
                parent=self,
                title="ذخیره خروجی CSV",
                defaultextension=".csv",
                initialfile=default_name,
                filetypes=[("CSV", "*.csv"), ("All files", "*.*")],
            )
        except Exception:
            log.exception("File dialog failed")
            return
        if not path:
            return
        try:
            rows = self.store.export_csv(path)
        except Exception:
            log.exception("CSV export failed")
            messagebox.showerror(
                "خطا", "خروجی گرفتن ممکن نشد. دسترسی به مسیر را بررسی کنید.", parent=self
            )
            return
        messagebox.showinfo(
            "خروجی ذخیره شد", f"{utils.fa(rows)} روز در فایل ذخیره شد.", parent=self
        )

    # ------------------------------------------------------------------- tabs
    def _on_tab(self, value: str) -> None:
        if value == "تاریخچه":
            self._view = "history"
            self._history.tkraise()
            self._refresh_history(force=True)
        else:
            self._view = "live"
            self._live.tkraise()
            self._last_chart_draw = 0.0

    # ------------------------------------------------------------------- loops
    def _tick(self) -> None:
        if self._closing:
            return
        try:
            self._drain_queue()
            self._update_ui()
            if self._view == "history" and self._is_visible():
                if time.monotonic() - self._last_history_refresh > 15:
                    self._refresh_history()
            if time.monotonic() - self._last_store_save > 20:
                self._last_store_save = time.monotonic()
                self.store.save()
            self._check_cap()
        except Exception:
            log.exception("UI tick failed")
        if self._closing:
            return
        delay = 200 if self._is_visible() else 1000
        try:
            self._tick_id = self.after(delay, self._tick)
        except tk.TclError:
            pass

    def _is_visible(self) -> bool:
        try:
            return self.state() == "normal" and bool(self.winfo_ismapped())
        except tk.TclError:
            return False

    def _update_ui(self) -> None:
        snapshot = self.monitor.snapshot()
        self._last_snapshot = snapshot
        self._update_status(snapshot)
        self._update_speeds(snapshot)
        self._update_totals(snapshot)
        self._update_cap(snapshot)
        self._update_footer(snapshot)
        self._update_tray(snapshot)
        if (
            self._view == "live"
            and self._is_visible()
            and time.monotonic() - self._last_chart_draw >= 0.9
        ):
            points = self.monitor.history(self.settings.chart_seconds)
            if points:
                self.chart.update([p[1] for p in points], [p[2] for p in points])
            self._last_chart_draw = time.monotonic()

    def _update_status(self, snapshot: Snapshot) -> None:
        if snapshot.nic:
            name = snapshot.ssid or snapshot.nic_label
            self._status_name.configure(text=name)
            subtitle = f"کارت شبکه: {snapshot.nic_label}"
            subtitle += " · خودکار" if snapshot.auto else " · دستی"
            self._status_sub.configure(text=subtitle)
            if snapshot.nic_up:
                self._status_chip.configure(
                    text="متصل",
                    fg_color=theme.GREEN_SOFT,
                    text_color=theme.GREEN,
                )
                self._status_dot.configure(fg_color=theme.GREEN)
                if snapshot.ssid:
                    signal = utils.fa(max(0, snapshot.signal))
                    self._status_signal.configure(text=f"سیگنال {signal}٪")
                elif snapshot.link_mbps:
                    self._status_signal.configure(
                        text=f"لینک {utils.fa(snapshot.link_mbps)} Mbps"
                    )
                else:
                    self._status_signal.configure(text="وصل")
            else:
                self._status_chip.configure(
                    text="قطع", fg_color=theme.RED_SOFT, text_color=theme.RED
                )
                self._status_dot.configure(fg_color=theme.RED)
                self._status_signal.configure(text="اتصال برقرار نیست")
        else:
            self._status_name.configure(text="کارت شبکه‌ای یافت نشد")
            self._status_sub.configure(text="یک کارت شبکه فعال انتخاب کنید")
            self._status_chip.configure(
                text="قطع", fg_color=theme.RED_SOFT, text_color=theme.RED
            )
            self._status_dot.configure(fg_color=theme.RED)
            self._status_signal.configure(text="")
        if snapshot.error:
            self._status_signal.configure(text=snapshot.error, text_color=theme.RED)
        else:
            self._status_signal.configure(text_color=theme.TEXT_FAINT)

    def _update_speeds(self, snapshot: Snapshot) -> None:
        down_value, down_unit = utils.speed_main(snapshot.down_speed)
        self._dl_val.configure(text=down_value)
        self._dl_unit.configure(text=down_unit)
        self._dl_alt.configure(text=utils.speed_alt(snapshot.down_speed))
        up_value, up_unit = utils.speed_main(snapshot.up_speed)
        self._up_val.configure(text=up_value)
        self._up_unit.configure(text=up_unit)
        self._up_alt.configure(text=utils.speed_alt(snapshot.up_speed))

    def _update_totals(self, snapshot: Snapshot) -> None:
        self._stat_session_down.configure(text=utils.fmt_bytes(snapshot.session_down))
        self._stat_session_up.configure(text=utils.fmt_bytes(snapshot.session_up))
        self._stat_session_total.configure(
            text=utils.fmt_bytes(snapshot.session_total)
        )
        self._stat_today.configure(text=utils.fmt_bytes(snapshot.today_total))

    def _update_cap(self, snapshot: Snapshot) -> None:
        settings = self.settings
        self._cap_chip.configure(
            text="امروز" if settings.cap_scope == "today" else "این جلسه"
        )
        if not settings.cap_enabled or settings.cap_bytes <= 0:
            self._cap_bar.set(0)
            self._cap_bar.configure(progress_color=theme.BORDER)
            self._cap_pct.configure(text="—", text_color=theme.TEXT_DIM)
            self._cap_remain.configure(text="سقفی تعیین نشده است")
            self._cap_total.configure(text="از تنظیمات تعیین کنید")
            return

        used = (
            snapshot.today_total
            if settings.cap_scope == "today"
            else snapshot.session_total
        )
        ratio = used / settings.cap_bytes if settings.cap_bytes else 0.0
        capped = min(1.0, max(0.0, ratio))
        color = theme.cap_color(ratio)
        self._cap_bar.set(capped)
        self._cap_bar.configure(progress_color=color)
        self._cap_pct.configure(text=f"{utils.fa(round(ratio * 100))}٪", text_color=color)
        if ratio >= 1.0:
            self._cap_remain.configure(text="به سقف مصرف رسیده‌اید", text_color=color)
        else:
            remaining = max(0, settings.cap_bytes - used)
            self._cap_remain.configure(
                text=f"باقی‌مانده: {utils.fmt_bytes(remaining)}",
                text_color=theme.TEXT_DIM,
            )
        self._cap_total.configure(text=f"از {utils.fmt_bytes(settings.cap_bytes)}")

    def _update_footer(self, snapshot: Snapshot) -> None:
        self._uptime_label.configure(
            text=f"مدت اجرا: {utils.fmt_seconds(snapshot.uptime)}"
        )

    def _update_tray(self, snapshot: Snapshot) -> None:
        if not self._tray or not self._tray.available:
            return
        now = time.monotonic()
        if now - self._last_tray_title < 2.0:
            return
        self._last_tray_title = now
        down = utils.fmt_bytes(snapshot.down_speed)
        up = utils.fmt_bytes(snapshot.up_speed)
        self._tray.set_title(f"NetMeter | ↓ {down}/s  ↑ {up}/s")

    def _check_cap(self) -> None:
        settings = self.settings
        if not settings.cap_enabled or settings.cap_bytes <= 0:
            self._cap_alerted = False
            return
        snapshot = self.monitor.snapshot()
        used = (
            snapshot.today_total
            if settings.cap_scope == "today"
            else snapshot.session_total
        )
        if used >= settings.cap_bytes:
            if not self._cap_alerted:
                self._cap_alerted = True
                self._fire_cap_alert(snapshot, used)
        elif used < settings.cap_bytes * 0.98:
            self._cap_alerted = False

    def _fire_cap_alert(self, snapshot: Snapshot, used: int) -> None:
        scope = "مصرف امروز" if self.settings.cap_scope == "today" else "مصرف این جلسه"
        message = (
            f"{scope} به سقف تعیین‌شده رسید.\n"
            f"مصرف: {utils.fmt_bytes(used)} از {utils.fmt_bytes(self.settings.cap_bytes)}"
        )
        if self.settings.notify_sound:
            threading.Thread(target=_beep, daemon=True).start()
        if self._tray and self._tray.available:
            self._tray.notify(message, "هشدار سقف مصرف")
        if self._is_visible():
            self._show_cap_alert(snapshot)
        else:
            self._cap_alert_pending = True

    def _show_cap_alert(self, snapshot: Snapshot) -> None:
        if self._closing:
            return
        if self._alert_window is not None and self._alert_window.winfo_exists():
            self._alert_window.lift()
            return
        used = (
            snapshot.today_total
            if self.settings.cap_scope == "today"
            else snapshot.session_total
        )
        try:
            self._alert_window = CapAlertDialog(self, used)
        except Exception:
            log.exception("Could not show cap alert")

    # -------------------------------------------------------------- history UI
    def refresh_history(self, force: bool = False) -> None:
        self._refresh_history(force=force)

    def _refresh_history(self, force: bool = False) -> None:
        if not force and time.monotonic() - self._last_history_refresh < 2.0:
            return
        self._last_history_refresh = time.monotonic()
        try:
            rows = self.store.recent(60)
            lifetime = self.store.lifetime()
            week = self.store.last_days(7)
            today = self.store.today()
            self._hist_today.configure(
                text=utils.fmt_bytes(today["down"] + today["up"])
            )
            self._hist_week.configure(
                text=utils.fmt_bytes(week["down"] + week["up"])
            )
            self._hist_total.configure(
                text=utils.fmt_bytes(lifetime["down"] + lifetime["up"])
            )
        except Exception:
            log.exception("Could not refresh history summary")
            return

        for child in self._history_list.winfo_children():
            child.destroy()

        max_total = max((row["total"] for row in rows), default=0) or 1
        today_key = utils.today_key()
        for index, row in enumerate(rows):
            self._history_row(row, index, max_total, today_key)

        if not rows:
            self._label(
                self._history_list,
                "هنوز مصرفی ثبت نشده است.",
                10,
                color=theme.TEXT_FAINT,
            ).pack(pady=20)

    def _history_row(self, row: dict, index: int, max_total: int, today_key: str) -> None:
        line = ctk.CTkFrame(
            self._history_list,
            fg_color=theme.CARD if index % 2 == 0 else theme.CARD_ALT,
            corner_radius=9,
            height=36,
        )
        line.pack(fill="x", pady=2)
        line.grid_columnconfigure(1, weight=1)

        date_text = "امروز" if row["key"] == today_key else utils.fa_date(row["date"])
        self._label(
            line,
            date_text,
            9,
            "bold" if row["key"] == today_key else "normal",
            theme.TEXT if row["key"] == today_key else theme.TEXT_DIM,
        ).grid(row=0, column=2, sticky="e", padx=(4, 10), pady=8)

        bar = ctk.CTkProgressBar(
            line,
            height=6,
            corner_radius=3,
            fg_color="#1a2431",
            progress_color=theme.GREEN if row["key"] != today_key else theme.AMBER,
        )
        bar.set(min(1.0, row["total"] / max_total))
        bar.grid(row=0, column=1, sticky="ew", padx=6)

        values = ctk.CTkFrame(line, fg_color="transparent")
        values.grid(row=0, column=0, sticky="w", padx=(10, 4))
        ctk.CTkLabel(
            values,
            text=f"↓ {utils.fmt_bytes(row['down'])}",
            font=self._font(8),
            text_color=theme.GREEN,
            width=64,
            anchor="w",
        ).pack(side="left")
        ctk.CTkLabel(
            values,
            text=f"↑ {utils.fmt_bytes(row['up'])}",
            font=self._font(8),
            text_color=theme.BLUE,
            width=58,
            anchor="w",
        ).pack(side="left")

    # ------------------------------------------------------------------ smoke
    def smoke_report(self) -> dict[str, Any]:
        """Widget-geometry diagnostics used by ``--smoke-gui``."""
        self.update_idletasks()
        self.update()
        problems: list[str] = []
        for widget in self._walk_widgets(self):
            try:
                if not widget.winfo_ismapped():
                    continue
                requested = widget.winfo_reqwidth()
                actual = widget.winfo_width()
                if requested > actual + 2 and isinstance(widget, ctk.CTkLabel):
                    text = widget.cget("text")
                    if text:
                        problems.append(
                            f"clip:{text[:24]}|req={requested}|w={actual}"
                        )
            except (tk.TclError, AttributeError):
                continue
        return {
            "window": [self.winfo_width(), self.winfo_height()],
            "chart": [self.chart.widget.winfo_width(), self.chart.widget.winfo_height()],
            "clipped": problems[:15],
            "view": self._view,
            "download": f"{self._dl_val.cget('text')} {self._dl_unit.cget('text')}",
            "upload": f"{self._up_val.cget('text')} {self._up_unit.cget('text')}",
            "today": self._stat_today.cget("text"),
            "cap": self._cap_pct.cget("text"),
            "status": self._status_name.cget("text"),
        }

    @staticmethod
    def _walk_widgets(widget):
        for child in widget.winfo_children():
            yield child
            yield from NetMeterApp._walk_widgets(child)


class CapAlertDialog(ctk.CTkToplevel):
    """Small modal shown when the data cap is reached."""

    def __init__(self, app: NetMeterApp, used: int) -> None:
        super().__init__(app, fg_color=theme.BG)
        self.app = app
        self.title("هشدار سقف مصرف")
        self.geometry("380x258")
        self.resizable(False, False)
        self.transient(app)
        self.attributes("-topmost", True)
        self.protocol("WM_DELETE_WINDOW", self.destroy)
        self.grid_columnconfigure(0, weight=1)

        badge = ctk.CTkLabel(
            self,
            text="!",
            width=44,
            height=44,
            corner_radius=22,
            fg_color=theme.RED_SOFT,
            text_color=theme.RED,
            font=(app.font, 24, "bold"),
        )
        badge.grid(row=0, column=0, pady=(20, 6))
        ctk.CTkLabel(
            self,
            text="سقف مصرف اینترنت",
            font=(app.font, 15, "bold"),
            text_color=theme.TEXT,
        ).grid(row=1, column=0)
        scope = "مصرف امروز" if app.settings.cap_scope == "today" else "مصرف این جلسه"
        detail = (
            f"{scope} به سقف تعیین‌شده رسید.\n"
            f"{utils.fmt_bytes(used)} از {utils.fmt_bytes(app.settings.cap_bytes)}"
        )
        ctk.CTkLabel(
            self,
            text=detail,
            font=(app.font, 10),
            text_color=theme.TEXT_DIM,
            justify="center",
        ).grid(row=2, column=0, pady=(4, 14))

        buttons = ctk.CTkFrame(self, fg_color="transparent")
        buttons.grid(row=3, column=0, pady=(0, 16))
        ctk.CTkButton(
            buttons,
            text="باشه",
            width=96,
            height=30,
            corner_radius=9,
            fg_color=theme.GREEN_SOFT,
            hover_color="#17483c",
            text_color=theme.GREEN,
            font=(app.font, 10, "bold"),
            command=self.destroy,
        ).pack(side="right", padx=(6, 0))
        ctk.CTkButton(
            buttons,
            text="تنظیم سقف جدید",
            width=112,
            height=30,
            corner_radius=9,
            fg_color=theme.CARD,
            hover_color=theme.HOVER,
            border_width=1,
            border_color=theme.BORDER,
            text_color=theme.TEXT_DIM,
            font=(app.font, 10),
            command=self._open_settings,
        ).pack(side="right")

        self.after(80, self._place)

    def _place(self) -> None:
        try:
            self.update_idletasks()
            parent = self.app
            x = parent.winfo_rootx() + (parent.winfo_width() - self.winfo_width()) // 2
            y = parent.winfo_rooty() + (parent.winfo_height() - self.winfo_height()) // 2
            self.geometry(f"+{max(0, x)}+{max(0, y)}")
            self.grab_set()
            self.focus_force()
        except tk.TclError:
            pass

    def _open_settings(self) -> None:
        self.destroy()
        self.app.open_settings()


class SettingsWindow(ctk.CTkToplevel):
    """All configuration in one scrollable sheet."""

    def __init__(self, app: NetMeterApp) -> None:
        super().__init__(app, fg_color=theme.BG)
        self.app = app
        self.settings = app.settings
        self.title("تنظیمات")
        self.geometry("446x700")
        self.minsize(430, 540)
        self.resizable(False, True)
        self.transient(app)
        self.protocol("WM_DELETE_WINDOW", self.destroy)

        self._label_to_name: dict[str, str] = {}
        self._interfaces: list = []
        self._build()
        self.after(80, self._place)
        self.after(120, self._load_interfaces)

    def _font(self, size: int, weight: str = "normal") -> tuple:
        return (self.app.font, size, weight)

    def _small_button(
        self, parent, text: str, command, width: int = 82, height: int = 26, **kwargs
    ):
        options = {
            "text": text,
            "command": command,
            "width": width,
            "height": height,
            "corner_radius": 8,
            "font": self._font(10, "bold"),
            "fg_color": theme.CARD_ALT,
            "hover_color": theme.HOVER,
            "text_color": theme.TEXT_DIM,
            "border_width": 1,
            "border_color": theme.BORDER,
        }
        options.update(kwargs)
        return ctk.CTkButton(parent, **options)

    def _section(self, title: str) -> ctk.CTkFrame:
        card = ctk.CTkFrame(
            self.body,
            fg_color=theme.CARD,
            corner_radius=14,
            border_width=1,
            border_color=theme.BORDER,
        )
        card.pack(fill="x", pady=(0, 10))
        ctk.CTkLabel(
            card,
            text=title,
            font=self._font(12, "bold"),
            text_color=theme.TEXT,
            anchor="e",
        ).pack(anchor="e", padx=14, pady=(10, 2))
        return card

    def _switch_row(self, parent, text: str, variable: tk.BooleanVar, command=None):
        row = ctk.CTkFrame(parent, fg_color="transparent")
        row.pack(fill="x", padx=14, pady=3)
        ctk.CTkLabel(
            row,
            text=text,
            font=self._font(10),
            text_color=theme.TEXT_DIM,
            anchor="e",
        ).pack(side="right")
        switch = ctk.CTkSwitch(
            row,
            text="",
            width=42,
            variable=variable,
            command=command,
            progress_color=theme.GREEN,
            button_color="#d7e1ef",
            button_hover_color="#ffffff",
            fg_color="#26313f",
        )
        switch.pack(side="left")
        return switch

    def _build(self) -> None:
        self.grid_rowconfigure(0, weight=1)
        self.grid_columnconfigure(0, weight=1)
        self.body = ctk.CTkScrollableFrame(
            self,
            fg_color="transparent",
            scrollbar_button_color=theme.BORDER,
            scrollbar_button_hover_color=theme.HOVER,
        )
        self.body.grid(row=0, column=0, sticky="nsew", padx=12, pady=(12, 0))

        # ------------------------------------------------------- network card
        network = self._section("کارت شبکه")
        row = ctk.CTkFrame(network, fg_color="transparent")
        row.pack(fill="x", padx=14, pady=(4, 2))
        self.auto_var = tk.BooleanVar(value=self.settings.auto_nic)
        self._switch_row(network, "تشخیص خودکار کارت شبکه فعال", self.auto_var, self._toggle_auto)

        self.nic_var = tk.StringVar(value="")
        self.nic_combo = ctk.CTkComboBox(
            network,
            values=["در حال شناسایی…"],
            variable=self.nic_var,
            font=self._font(10),
            dropdown_font=self._font(10),
            height=32,
            corner_radius=8,
            fg_color=theme.CARD_ALT,
            border_color=theme.BORDER,
            button_color=theme.BORDER,
            button_hover_color=theme.HOVER,
            dropdown_fg_color=theme.CARD,
            dropdown_hover_color=theme.HOVER,
            dropdown_text_color=theme.TEXT,
            text_color=theme.TEXT,
            justify="right",
        )
        self.nic_combo.pack(fill="x", padx=14, pady=(4, 2))
        self._small_button(
            network, "به‌روزرسانی فهرست", self._reload_interfaces, width=108
        ).pack(anchor="e", padx=14)
        ctk.CTkLabel(
            network,
            text="برای هات‌اسپات گوشی، کارت Wi-Fi همان گوشی را انتخاب کنید. آمار فقط از همان کارت خوانده می‌شود.",
            font=self._font(9),
            text_color=theme.TEXT_FAINT,
            anchor="e",
            justify="right",
            wraplength=380,
        ).pack(anchor="e", padx=14, pady=(4, 10))

        # ---------------------------------------------------- sampling section
        sampling = self._section("نمایش و نمونه‌برداری")
        line = ctk.CTkFrame(sampling, fg_color="transparent")
        line.pack(fill="x", padx=14, pady=(4, 2))
        ctk.CTkLabel(
            line, text="فاصله به‌روزرسانی", font=self._font(10), text_color=theme.TEXT_DIM
        ).pack(side="right")
        current_interval = self.settings.interval
        interval_label = min(
            INTERVAL_LABELS.items(), key=lambda item: abs(item[1] - current_interval)
        )[0]
        self.interval_var = tk.StringVar(value=interval_label)
        ctk.CTkComboBox(
            line,
            values=list(INTERVAL_LABELS.keys()),
            variable=self.interval_var,
            width=118,
            height=30,
            corner_radius=8,
            font=self._font(10),
            dropdown_font=self._font(10),
            fg_color=theme.CARD_ALT,
            border_color=theme.BORDER,
            button_color=theme.BORDER,
            button_hover_color=theme.HOVER,
            dropdown_fg_color=theme.CARD,
            dropdown_hover_color=theme.HOVER,
            dropdown_text_color=theme.TEXT,
            text_color=theme.TEXT,
            justify="right",
        ).pack(side="left")
        ctk.CTkLabel(
            sampling,
            text="فاصله کوتاه‌تر دقت بیشتری می‌دهد؛ مصرف CPU کمی بالاتر می‌رود.",
            font=self._font(9),
            text_color=theme.TEXT_FAINT,
            anchor="e",
            wraplength=380,
        ).pack(anchor="e", padx=14, pady=(2, 10))

        # ------------------------------------------------------------- cap
        cap = self._section("سقف مصرف")
        self.cap_switch_var = tk.BooleanVar(value=self.settings.cap_enabled)
        self._switch_row(cap, "فعال بودن سقف و هشدار", self.cap_switch_var, self._toggle_cap)

        entry_line = ctk.CTkFrame(cap, fg_color="transparent")
        entry_line.pack(fill="x", padx=14, pady=(4, 2))
        ctk.CTkLabel(
            entry_line,
            text="سقف (مگابایت)",
            font=self._font(10),
            text_color=theme.TEXT_DIM,
        ).pack(side="right")
        self.cap_var = tk.StringVar(
            value=utils.fmt_mb_input(self.settings.cap_bytes)
            if self.settings.cap_bytes
            else ""
        )
        self.cap_entry = ctk.CTkEntry(
            entry_line,
            textvariable=self.cap_var,
            width=120,
            height=30,
            corner_radius=8,
            font=self._font(11),
            fg_color=theme.CARD_ALT,
            border_color=theme.BORDER,
            justify="center",
            placeholder_text="مثلاً 500",
            placeholder_text_color=theme.TEXT_FAINT,
        )
        self.cap_entry.pack(side="left")

        presets = ctk.CTkFrame(cap, fg_color="transparent")
        presets.pack(fill="x", padx=14, pady=(2, 2))
        for label, value in (("۱۰۰", 100), ("۲۰۰", 200), ("۵۰۰", 500), ("۱ گیگ", 1024)):
            self._small_button(
                presets,
                label,
                lambda number=value: self._apply_preset(number),
                width=56,
                height=24,
            ).pack(side="right", padx=(4, 0))

        scope_line = ctk.CTkFrame(cap, fg_color="transparent")
        scope_line.pack(fill="x", padx=14, pady=(4, 2))
        ctk.CTkLabel(
            scope_line,
            text="سقف بر اساس",
            font=self._font(10),
            text_color=theme.TEXT_DIM,
        ).pack(side="right")
        self.scope_var = tk.StringVar(value=SCOPE_LABELS_REVERSE[self.settings.cap_scope])
        self.scope_segment = ctk.CTkSegmentedButton(
            scope_line,
            values=["امروز", "این جلسه"],
            variable=self.scope_var,
            font=self._font(9),
            height=28,
            corner_radius=8,
            fg_color=theme.CARD_ALT,
            selected_color=theme.HOVER,
            selected_hover_color=theme.HOVER,
            unselected_color=theme.CARD_ALT,
            unselected_hover_color=theme.HOVER,
            text_color=theme.TEXT_DIM,
            border_width=2,
        )
        self.scope_segment.pack(side="left")
        ctk.CTkLabel(
            cap,
            text="به‌محض رسیدن مصرف به سقف، هشدار صوتی و اعلان سینی نمایش داده می‌شود.",
            font=self._font(9),
            text_color=theme.TEXT_FAINT,
            anchor="e",
            wraplength=380,
        ).pack(anchor="e", padx=14, pady=(2, 10))

        # --------------------------------------------------------- behaviour
        behaviour = self._section("رفتار برنامه")
        self.close_var = tk.BooleanVar(value=self.settings.close_to_tray)
        self._switch_row(behaviour, "بستن پنجره → سینی سیستم", self.close_var)
        self.minimize_var = tk.BooleanVar(value=self.settings.minimize_to_tray)
        self._switch_row(behaviour, "کوچک کردن پنجره → سینی سیستم", self.minimize_var)
        self.start_min_var = tk.BooleanVar(value=self.settings.start_minimized)
        self._switch_row(behaviour, "شروع برنامه به‌صورت مینیمایز", self.start_min_var)
        self.autostart_var = tk.BooleanVar(value=startup.is_enabled())
        self._switch_row(behaviour, "اجرای خودکار هنگام ورود به ویندوز", self.autostart_var)
        self.sound_var = tk.BooleanVar(value=self.settings.notify_sound)
        self._switch_row(behaviour, "هشدار صوتی هنگام رسیدن به سقف", self.sound_var)

        # -------------------------------------------------------------- data
        data_card = self._section("داده‌ها")
        data_buttons = ctk.CTkFrame(data_card, fg_color="transparent")
        data_buttons.pack(fill="x", padx=14, pady=(4, 2))
        self._small_button(
            data_buttons, "صفر کردن آمار جلسه", self.app.reset_session, width=132
        ).pack(side="right", padx=(4, 0))
        self._small_button(
            data_buttons, "صفر کردن مصرف امروز", self.app.reset_today, width=142
        ).pack(side="right")
        self._small_button(
            data_buttons, "پوشه داده", self.app.open_data_folder, width=84
        ).pack(side="left")
        ctk.CTkLabel(
            data_card,
            text=f"مسیر ذخیره‌سازی: {config.data_dir()}",
            font=self._font(8),
            text_color=theme.TEXT_FAINT,
            anchor="e",
            justify="right",
            wraplength=390,
        ).pack(anchor="e", padx=14, pady=(4, 10))

        # ------------------------------------------------------------- about
        about = self._section("درباره")
        ctk.CTkLabel(
            about,
            text=(
                f"نِت‌متر نسخه {utils.fa(__version__)} — ساخته‌شده با Python، "
                "psutil، CustomTkinter و matplotlib.\n"
                "هیچ داده‌ای به سرور یا سرویس خارجی ارسال نمی‌شود."
            ),
            font=self._font(9),
            text_color=theme.TEXT_FAINT,
            anchor="e",
            justify="right",
            wraplength=390,
        ).pack(anchor="e", padx=14, pady=(2, 10))

        # ------------------------------------------------------------ footer
        self._error_label = ctk.CTkLabel(
            self,
            text="",
            font=self._font(9),
            text_color=theme.RED,
            anchor="e",
            wraplength=410,
        )
        self._error_label.grid(row=1, column=0, sticky="ew", padx=16)

        bar = ctk.CTkFrame(self, fg_color="transparent")
        bar.grid(row=2, column=0, sticky="ew", padx=14, pady=(4, 12))
        bar.grid_columnconfigure(0, weight=1)
        ctk.CTkButton(
            bar,
            text="ذخیره",
            height=34,
            width=120,
            corner_radius=10,
            fg_color=theme.GREEN,
            hover_color="#27bd92",
            text_color="#062018",
            font=self._font(11, "bold"),
            command=self._save,
        ).grid(row=0, column=1, sticky="e")
        ctk.CTkButton(
            bar,
            text="انصراف",
            height=34,
            width=94,
            corner_radius=10,
            fg_color=theme.CARD,
            hover_color=theme.HOVER,
            border_width=1,
            border_color=theme.BORDER,
            text_color=theme.TEXT_DIM,
            font=self._font(10),
            command=self.destroy,
        ).grid(row=0, column=0, sticky="w")

        self._toggle_auto()
        self._toggle_cap()

    # ------------------------------------------------------------------ helpers
    def _place(self) -> None:
        try:
            self.update_idletasks()
            parent = self.app
            x = parent.winfo_rootx() + (parent.winfo_width() - self.winfo_width()) // 2
            y = parent.winfo_rooty() + max(
                0, (parent.winfo_height() - self.winfo_height()) // 2
            )
            self.geometry(f"+{max(0, x)}+{max(0, y)}")
            self.grab_set()
        except tk.TclError:
            pass

    def _load_interfaces(self) -> None:
        try:
            interfaces = self.app.monitor.interfaces(refresh=True)
        except Exception:
            log.exception("Could not list interfaces")
            interfaces = []
        self._interfaces = interfaces
        label_to_name: dict[str, str] = {}
        values: list[str] = []
        for info in interfaces:
            label = info.label()
            if label in label_to_name:
                label = f"{label} ({info.name})"
            label_to_name[label] = info.name
            values.append(label)
        if not values:
            values = ["کارت شبکه‌ای یافت نشد"]
        self._label_to_name = label_to_name
        self.nic_combo.configure(values=values)
        desired = self.settings.nic
        selected = None
        for label, name in label_to_name.items():
            if name == desired:
                selected = label
                break
        if selected is None and values:
            selected = values[0]
        self.nic_var.set(selected or "")
        self._toggle_auto()

    def _reload_interfaces(self) -> None:
        self.nic_combo.configure(values=["در حال شناسایی…"])
        self.after(50, self._load_interfaces)

    def _toggle_auto(self) -> None:
        auto = bool(self.auto_var.get())
        try:
            self.nic_combo.configure(state="disabled" if auto else "normal")
        except Exception:
            pass

    def _toggle_cap(self) -> None:
        enabled = bool(self.cap_switch_var.get())
        state = "normal" if enabled else "disabled"
        try:
            self.cap_entry.configure(state=state)
        except Exception:
            pass

    def _apply_preset(self, value: int) -> None:
        self.cap_var.set(str(value))
        self.cap_switch_var.set(True)
        self._toggle_cap()

    def _error(self, message: str) -> None:
        self._error_label.configure(text=message)

    def _save(self) -> None:
        try:
            auto = bool(self.auto_var.get())
            nic: str | None = None
            if not auto:
                nic = self._label_to_name.get(self.nic_var.get())
                if not nic:
                    self._error("لطفاً یک کارت شبکه از فهرست انتخاب کنید.")
                    return
            interval = INTERVAL_LABELS.get(self.interval_var.get(), 1.0)
            cap_enabled = bool(self.cap_switch_var.get())
            raw = utils.to_ascii_digits(self.cap_var.get()).strip().replace(",", "")
            cap_bytes = 0
            if raw:
                try:
                    megabytes = float(raw)
                except ValueError:
                    self._error("سقف مصرف باید یک عدد معتبر باشد.")
                    return
                if megabytes < 0:
                    self._error("سقف مصرف نمی‌تواند منفی باشد.")
                    return
                cap_bytes = int(megabytes * 1024 * 1024)
                if cap_bytes > config.MAX_CAP_BYTES:
                    self._error("سقف مصرف بیش از حد بزرگ است.")
                    return
            if cap_enabled and cap_bytes <= 0:
                self._error("مقدار سقف را وارد کنید یا گزینه فعال بودن را خاموش کنید.")
                return

            self.settings.auto_nic = auto
            self.settings.nic = nic
            self.settings.interval = interval
            self.settings.cap_bytes = cap_bytes
            self.settings.cap_enabled = bool(cap_enabled and cap_bytes > 0)
            self.settings.cap_scope = SCOPE_LABELS.get(self.scope_var.get(), "today")
            self.settings.close_to_tray = bool(self.close_var.get())
            self.settings.minimize_to_tray = bool(self.minimize_var.get())
            self.settings.start_minimized = bool(self.start_min_var.get())
            self.settings.autostart = bool(self.autostart_var.get())
            self.settings.notify_sound = bool(self.sound_var.get())

            autostart_ok = startup.set_enabled(self.settings.autostart)
            self.settings.autostart = startup.is_enabled()
            if not self.settings.save():
                self._error("ذخیره تنظیمات ممکن نشد (دسترسی به پوشه داده).")
                return
            self.app.apply_settings()
            if not autostart_ok:
                messagebox.showwarning(
                    "اجرای خودکار",
                    "تنظیمات ذخیره شد، اما ثبت اجرای خودکار در ویندوز ممکن نشد.",
                    parent=self,
                )
            self.destroy()
        except Exception:
            log.exception("Saving settings failed")
            self._error("خطای غیرمنتظره در ذخیره تنظیمات.")
