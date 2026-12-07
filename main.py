"""Entry point for NetMeter.

Usage
-----
    python main.py                 # normal start
    python main.py --minimized     # start hidden in the tray
    python main.py --demo          # synthetic traffic (no real counters)
    python main.py --selftest      # headless check of all subsystems
    python main.py --smoke-gui out.png [--smoke-tab history]

The application is fully offline: it only reads local network counters and
writes JSON/CSV files inside the user's own data folder.
"""

from __future__ import annotations

import argparse
import ctypes
import json
import logging
import os
import sys
import tempfile
import time
import traceback
from logging.handlers import RotatingFileHandler
from pathlib import Path

APP_NAME = "NetMeter"
MUTEX_NAME = "Local\\NetMeter_SingleInstance_v1"
ERROR_ALREADY_EXISTS = 183

log = logging.getLogger("netmeter")
_mutex_handle = None


# --------------------------------------------------------------------- logging
def setup_logging(verbose: bool = False) -> None:
    from netmeter import config

    level = logging.DEBUG if verbose else logging.INFO
    root = logging.getLogger()
    root.setLevel(level)
    formatter = logging.Formatter(
        "%(asctime)s %(levelname)-7s %(name)s: %(message)s", "%Y-%m-%d %H:%M:%S"
    )

    try:
        path = config.log_path()
        handler = RotatingFileHandler(
            path, maxBytes=512 * 1024, backupCount=2, encoding="utf-8"
        )
        handler.setFormatter(formatter)
        root.addHandler(handler)
    except OSError:
        pass

    if sys.stderr is not None:
        console = logging.StreamHandler()
        console.setFormatter(formatter)
        root.addHandler(console)


def _install_exception_hooks() -> None:
    def handle(exc_type, exc_value, exc_tb):
        log.critical(
            "Unhandled exception:\n%s",
            "".join(traceback.format_exception(exc_type, exc_value, exc_tb)),
        )

    sys.excepthook = handle
    if hasattr(sys, "unhandled_exception_hook"):
        sys.unhandled_exception_hook = handle  # type: ignore[attr-defined]

    import threading

    def thread_hook(args) -> None:
        if args.exc_type is SystemExit:
            return
        log.critical(
            "Unhandled thread exception in %s:\n%s",
            getattr(args.thread, "name", "?"),
            "".join(
                traceback.format_exception(
                    args.exc_type, args.exc_value, args.exc_traceback
                )
            ),
        )

    threading.excepthook = thread_hook


# ----------------------------------------------------------------- single inst
def _enable_dpi_awareness() -> None:
    """Make the process per-monitor DPI aware before Tk initialises."""
    if os.name != "nt":
        return
    try:
        ctypes.windll.shcore.SetProcessDpiAwareness(2)
    except Exception:
        try:
            ctypes.windll.user32.SetProcessDPIAware()
        except Exception:
            log.debug("Could not enable DPI awareness", exc_info=True)


def acquire_single_instance() -> bool:
    """Return True when this is the only running copy."""
    global _mutex_handle
    if os.name != "nt":
        return True
    try:
        kernel32 = ctypes.WinDLL("kernel32", use_last_error=True)
        kernel32.CreateMutexW.argtypes = [
            ctypes.c_void_p,
            ctypes.c_bool,
            ctypes.c_wchar_p,
        ]
        kernel32.CreateMutexW.restype = ctypes.c_void_p
        handle = kernel32.CreateMutexW(None, False, MUTEX_NAME)
        if not handle:
            return True
        _mutex_handle = handle
        return ctypes.get_last_error() != ERROR_ALREADY_EXISTS
    except Exception:
        log.debug("Single-instance check failed", exc_info=True)
        return True


def release_single_instance() -> None:
    global _mutex_handle
    if _mutex_handle and os.name == "nt":
        try:
            ctypes.windll.kernel32.CloseHandle(_mutex_handle)
        except Exception:
            pass
        _mutex_handle = None


def _show_already_running() -> None:
    if os.name != "nt" or sys.stdout is not None:
        return
    try:
        ctypes.windll.user32.MessageBoxW(
            None,
            "نِت‌متر از قبل در حال اجرا است. آیکون آن را در سینی سیستم ببینید.",
            "نِت‌متر",
            0x00000040,  # MB_ICONINFORMATION
        )
    except Exception:
        pass


# -------------------------------------------------------------------- selftest
def run_selftest() -> int:
    """Exercise every non-GUI subsystem.  Returns a process exit code."""
    import datetime as dt

    from netmeter import __version__, config, icon, utils, wifi
    from netmeter.monitor import Monitor
    from netmeter.storage import UsageStore

    failures: list[str] = []
    checks = 0

    def check(name: str, condition: bool, detail: str = "") -> None:
        nonlocal checks
        checks += 1
        if condition:
            print(f"  ok   {name}")
            return
        failures.append(f"{name} {detail}".strip())
        print(f"  FAIL {name} {detail}")

    print(f"NetMeter {__version__} selftest")
    print(f"python {sys.version.split()[0]} on {sys.platform}")
    print(f"data dir: {config.data_dir()}")

    # -- utilities ---------------------------------------------------------
    check("persian digits", utils.fa("123.4") == "۱۲۳٫۴", utils.fa("123.4"))
    check("ascii digits roundtrip", utils.to_ascii_digits("۱٬۲۳۴") == "1,234")
    check(
        "jalali 2026-12-07",
        utils.gregorian_to_jalali(2026, 12, 7) == (1405, 9, 16),
    )
    check(
        "jalali 2024-03-20",
        utils.gregorian_to_jalali(2024, 3, 20) == (1403, 1, 1),
    )
    check("bytes MB", utils.fmt_bytes(5 * 1024 * 1024).endswith("MB"))
    check("speed split", utils.speed_main(512000) == ("۵۰۰", "KB/s"))
    check("clock", utils.fmt_seconds(3671) == "۰۱:۰۱:۱۱")

    # -- settings ----------------------------------------------------------
    settings_file = config.data_dir() / "selftest-settings.json"
    settings = config.Settings(
        {
            "interval": 2.0,
            "cap_bytes": 500 * 1024 * 1024,
            "cap_scope": "session",
            "auto_nic": False,
            "nic": "Wi-Fi",
            "geometry": "480x800+10+10",
        }
    )
    check("settings save", settings.save(settings_file))
    loaded = config.Settings.load(settings_file)
    check(
        "settings roundtrip",
        loaded.interval == 2.0
        and loaded.cap_bytes == 500 * 1024 * 1024
        and loaded.cap_scope == "session"
        and loaded.nic == "Wi-Fi"
        and loaded.geometry == "480x800+10+10",
    )
    settings_file.unlink(missing_ok=True)

    # -- storage -----------------------------------------------------------
    store_file = config.data_dir() / "selftest-usage.json"
    store_file.unlink(missing_ok=True)
    store = UsageStore(store_file)
    store.add(1024 * 1024, 256 * 1024)
    today = store.today()
    check("store today", today["down"] == 1048576 and today["up"] == 262144)
    check("store lifetime", store.lifetime()["down"] == 1048576)
    store.add(2048, 1024, day=(dt.date.today() - dt.timedelta(days=1)).isoformat())
    week = store.last_days(7)
    check("store week window", week["down"] == 1048576 + 2048)
    rows = store.recent(10)
    check("store recent non-empty", len(rows) == 2, str(len(rows)))
    check("store save", store.save(force=True))
    reloaded = UsageStore(store_file)
    check(
        "store reload",
        reloaded.today()["down"] == 1048576 and len(reloaded.days) == 2,
    )
    csv_target = config.data_dir() / "selftest-export.csv"
    exported = store.export_csv(csv_target)
    check(
        "csv export",
        exported == 2 and csv_target.exists() and csv_target.stat().st_size > 0,
    )
    csv_target.unlink(missing_ok=True)
    store.reset_today()
    check("store reset today", store.today()["down"] == 0)
    check("store clear", store.clear() or store.lifetime()["down"] == 0)
    store_file.unlink(missing_ok=True)

    # -- interfaces / wifi -------------------------------------------------
    try:
        interfaces = []
        import psutil

        interfaces = list(psutil.net_if_stats())
        check("psutil interfaces", isinstance(interfaces, list), str(len(interfaces)))
    except Exception as exc:  # pragma: no cover
        check("psutil interfaces", False, repr(exc))
    try:
        wifi_map = wifi.get_wifi_map()
        check("wifi enumeration", isinstance(wifi_map, dict), str(len(wifi_map)))
    except Exception as exc:  # pragma: no cover
        check("wifi enumeration", False, repr(exc))

    # -- icon --------------------------------------------------------------
    ico = config.data_dir() / "selftest.ico"
    try:
        icon.ensure_ico(ico)
        check("icon build", ico.exists() and ico.stat().st_size > 2000)
    except Exception as exc:  # pragma: no cover
        check("icon build", False, repr(exc))
    finally:
        ico.unlink(missing_ok=True)

    # -- demo monitor ------------------------------------------------------
    demo_store = UsageStore(config.data_dir() / "selftest-demo.json")
    demo_settings = config.Settings({"interval": 0.5})
    demo = Monitor(demo_store, demo_settings, demo=True)
    demo.start()
    time.sleep(2.4)
    snap = demo.snapshot()
    history = demo.history(10)
    demo.stop()
    check("demo speeds", snap.down_speed > 1024 and snap.up_speed > 0,
          f"{snap.down_speed:.0f}/{snap.up_speed:.0f}")
    check("demo session totals", snap.session_total > 0, str(snap.session_total))
    check("demo history", len(history) >= 3, str(len(history)))
    check("demo nic", snap.nic == "Wi-Fi" and snap.ssid == "NetMeter Demo")
    demo_store.save(force=True)
    (config.data_dir() / "selftest-demo.json").unlink(missing_ok=True)

    # -- real monitor ------------------------------------------------------
    real_store = UsageStore(config.data_dir() / "selftest-real.json")
    real = Monitor(real_store, config.Settings({"interval": 0.5}))
    real.start()
    time.sleep(2.4)
    real_snap = real.snapshot()
    real.stop()
    check(
        "real monitor samples",
        real_snap.ts > 0 and real_snap.down_speed >= 0,
        f"nic={real_snap.nic!r} down={real_snap.down_speed:.0f}",
    )
    check("real monitor no error", not real_snap.error, real_snap.error)
    real_store.save(force=True)
    (config.data_dir() / "selftest-real.json").unlink(missing_ok=True)

    print()
    if failures:
        print(f"FAILED {len(failures)} of {checks} checks")
        for failure in failures:
            print(f"  - {failure}")
        return 1
    print(f"PASSED all {checks} checks")
    return 0


# ---------------------------------------------------------------------- smoke
def run_smoke(path: str, tab: str, keep_alive: bool = False) -> int:
    """Launch the GUI in demo mode, screenshot it, then exit.

    Used to verify layout/Persian rendering without manual interaction.
    ``tab`` may be live, history, settings or alert.
    """
    from PIL import ImageGrab

    from netmeter import config
    from netmeter.gui import NetMeterApp
    from netmeter.monitor import Monitor
    from netmeter.storage import UsageStore

    target = Path(path).expanduser().resolve()
    target.parent.mkdir(parents=True, exist_ok=True)

    settings = config.Settings({"interval": 1.0})
    store = UsageStore(config.data_dir() / "smoke-usage.json")
    monitor = Monitor(store, settings, demo=True)
    monitor.start()

    app = NetMeterApp(
        settings,
        store,
        monitor,
        demo=True,
        start_minimized=False,
        enable_tray=False,
    )
    result: dict[str, object] = {"ok": False}

    def grab(widget) -> tuple[int, int]:
        widget.update_idletasks()
        widget.update()
        full = ImageGrab.grab()
        screen_width = widget.winfo_screenwidth() or full.width
        scale = full.width / screen_width if screen_width else 1.0
        x = widget.winfo_rootx()
        y = widget.winfo_rooty()
        width = widget.winfo_width()
        height = widget.winfo_height()
        box = (
            int(x * scale),
            int(y * scale),
            int((x + width) * scale),
            int((y + height) * scale),
        )
        image = full.crop(box)
        image.save(target)
        return image.size

    def capture() -> None:
        try:
            if tab == "settings":
                dialog = app._settings_window
                if dialog is None or not dialog.winfo_exists():
                    raise RuntimeError("settings window was not created")
                result["image_size"] = list(grab(dialog))
                result["dialog"] = "settings"
                dialog.autostart_var.set(False)
                dialog._save()
                result["settings_saved"] = not dialog.winfo_exists()
            elif tab == "alert":
                dialog = app._alert_window
                if dialog is None or not dialog.winfo_exists():
                    raise RuntimeError("cap alert dialog was not created")
                result["image_size"] = list(grab(dialog))
                result["dialog"] = "alert"
            else:
                result["image_size"] = list(grab(app))
            result.update(app.smoke_report())
            result["image"] = str(target)
            result["ok"] = True
        except Exception as exc:  # pragma: no cover - diagnostics only
            log.exception("Smoke capture failed")
            result["error"] = repr(exc)
            result["trace"] = traceback.format_exc()
        finally:
            try:
                app.quit_app()
            except Exception:
                log.exception("Smoke shutdown failed")

    def prepare() -> None:
        try:
            if tab == "history":
                app._on_tab("تاریخچه")
            elif tab == "settings":
                app.open_settings()
            elif tab == "alert":
                snapshot = app.monitor.snapshot()
                app.settings.cap_enabled = True
                app.settings.cap_scope = "today"
                app.settings.cap_bytes = max(1, snapshot.today_total)
                app._show_cap_alert(snapshot)
            app.lift()
            app.attributes("-topmost", True)
            app.update_idletasks()
            app.update()
        except Exception:
            log.exception("Smoke preparation failed")
        app.after(1400 if tab in ("settings", "alert") else 250, capture)

    delay = 2800
    app.after(delay, prepare)
    if keep_alive:
        app.after(20000, lambda: app.quit_app())
    app.mainloop()
    try:
        monitor.stop()
    except Exception:
        pass

    print(json.dumps(result, ensure_ascii=False, indent=2))
    if result.get("ok"):
        print(f"SMOKE OK -> {target}")
        return 0
    print("SMOKE FAILED")
    return 1


# ----------------------------------------------------------------------- main
def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        prog="NetMeter",
        description="مانیتور مصرف اینترنت — live upload/download monitor",
    )
    parser.add_argument("--demo", action="store_true", help="use synthetic traffic")
    parser.add_argument(
        "--minimized", action="store_true", help="start hidden in the tray"
    )
    parser.add_argument(
        "--no-tray", action="store_true", help="disable the system tray icon"
    )
    parser.add_argument("--selftest", action="store_true", help="run headless checks")
    parser.add_argument(
        "--smoke-gui",
        metavar="PNG",
        help="screenshot the live window (demo data) and exit",
    )
    parser.add_argument(
        "--smoke-tab",
        choices=("live", "history", "settings", "alert"),
        default="live",
        help="screen to show in --smoke-gui mode",
    )
    parser.add_argument("--verbose", action="store_true", help="debug logging")
    parser.add_argument("--version", action="store_true", help="print version")
    parser.add_argument(
        "--exit-after",
        type=float,
        default=0.0,
        metavar="SECONDS",
        help=argparse.SUPPRESS,
    )
    return parser


def main(argv: list[str] | None = None) -> int:
    args = build_parser().parse_args(argv)

    # Must run before Tk creates any window, otherwise Windows reports a
    # virtualised screen size while CustomTkinter still applies DPI scaling,
    # which makes the window taller than the display.
    _enable_dpi_awareness()

    # Test modes get a throw-away data folder so they never touch real history.
    if (args.selftest or args.smoke_gui) and not os.environ.get("NETMETER_HOME"):
        temp_home = Path(tempfile.mkdtemp(prefix="netmeter-test-"))
        os.environ["NETMETER_HOME"] = str(temp_home)

    # A windowed (pythonw / PyInstaller) build has no stdout; send test output
    # to a file so --selftest and --smoke-gui still work from the .exe.
    if (args.selftest or args.smoke_gui) and sys.stdout is None:
        try:
            if args.smoke_gui:
                report = Path(args.smoke_gui).expanduser().with_suffix(".report.txt")
            else:
                report = Path(tempfile.gettempdir()) / "netmeter-selftest.txt"
            report.parent.mkdir(parents=True, exist_ok=True)
            handle = open(report, "w", encoding="utf-8", buffering=1)
            sys.stdout = handle
            sys.stderr = handle
        except OSError:
            pass

    setup_logging(args.verbose)
    _install_exception_hooks()

    from netmeter import __version__

    if args.version:
        print(f"NetMeter {__version__}")
        return 0

    if args.selftest:
        return run_selftest()

    if args.smoke_gui:
        return run_smoke(args.smoke_gui, args.smoke_tab)

    if not acquire_single_instance():
        log.info("Another NetMeter instance is already running")
        _show_already_running()
        return 0

    # Imported late so the test paths above stay fast and headless.
    from netmeter import config
    from netmeter.gui import NetMeterApp
    from netmeter.monitor import Monitor
    from netmeter.storage import UsageStore

    try:
        settings = config.Settings.load()
        store = UsageStore()
        store.prune(settings.history_days)
        monitor = Monitor(store, settings, demo=args.demo)
        monitor.start()

        app = NetMeterApp(
            settings,
            store,
            monitor,
            demo=args.demo,
            start_minimized=args.minimized,
            enable_tray=not args.no_tray,
        )
        if args.exit_after > 0:
            app.after(max(500, int(args.exit_after * 1000)), app.quit_app)
        exit_code = 0
        try:
            app.mainloop()
        finally:
            try:
                monitor.stop()
            except Exception:
                log.exception("Monitor stop failed")
            try:
                store.save(force=True)
            except Exception:
                log.exception("Final usage save failed")
        return exit_code
    except Exception:
        log.exception("Fatal startup error")
        if os.name == "nt":
            try:
                ctypes.windll.user32.MessageBoxW(
                    None,
                    "اجرای برنامه با خطا مواجه شد. فایل netmeter.log را بررسی کنید.",
                    "نِت‌متر",
                    0x00000010,  # MB_ICONERROR
                )
            except Exception:
                pass
        return 1
    finally:
        release_single_instance()


if __name__ == "__main__":
    sys.exit(main())
