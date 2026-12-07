"""System tray integration (optional dependency: pystray)."""

from __future__ import annotations

import logging
import threading

log = logging.getLogger(__name__)


class TrayIcon:
    """Thin wrapper around pystray that never raises into the GUI thread."""

    def __init__(self, app, image) -> None:
        self.app = app
        self.image = image
        self.icon = None
        self.available = False
        self._thread: threading.Thread | None = None

    # ------------------------------------------------------------------ start
    def start(self) -> bool:
        try:
            import pystray
        except Exception as exc:  # pragma: no cover - depends on environment
            log.warning("Tray icon unavailable: %s", exc)
            return False

        try:
            menu = pystray.Menu(
                pystray.MenuItem(
                    "نمایش پنجره",
                    lambda *_: self.app.ui_call(self.app.show_window),
                    default=True,
                ),
                pystray.MenuItem(
                    "تنظیمات",
                    lambda *_: self.app.ui_call(self.app.open_settings),
                ),
                pystray.Menu.SEPARATOR,
                pystray.MenuItem(
                    "صفر کردن آمار این جلسه",
                    lambda *_: self.app.ui_call(self.app.reset_session),
                ),
                pystray.Menu.SEPARATOR,
                pystray.MenuItem(
                    "خروج",
                    lambda *_: self.app.ui_call(self.app.quit_app),
                ),
            )
            self.icon = pystray.Icon("NetMeter", self.image, "نِت‌متر", menu)
            try:
                self.icon.run_detached()
            except Exception:
                self._thread = threading.Thread(
                    target=self.icon.run, name="netmeter-tray", daemon=True
                )
                self._thread.start()
            self.available = True
            log.info("Tray icon started")
            return True
        except Exception as exc:  # pragma: no cover
            log.warning("Could not start tray icon: %s", exc)
            self.icon = None
            return False

    # ------------------------------------------------------------------ calls
    def notify(self, message: str, title: str = "نِت‌متر") -> None:
        if not self.icon:
            return
        try:
            self.icon.notify(message, title)
        except Exception as exc:
            log.debug("Tray notification failed: %s", exc)

    def set_title(self, text: str) -> None:
        if not self.icon:
            return
        try:
            self.icon.title = text
        except Exception as exc:
            log.debug("Tray tooltip update failed: %s", exc)

    def stop(self) -> None:
        if not self.icon:
            return
        try:
            self.icon.stop()
        except Exception as exc:
            log.debug("Tray stop failed: %s", exc)
        self.icon = None
        self.available = False
