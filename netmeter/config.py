"""Application paths and persistent settings."""

from __future__ import annotations

import json
import logging
import os
import re
import tempfile
from pathlib import Path
from typing import Any

log = logging.getLogger(__name__)

APP_FOLDER = "NetMeter"
SETTINGS_FILE = "settings.json"
HISTORY_FILE = "usage.json"
LOG_FILE = "netmeter.log"
ICON_FILE = "netmeter.ico"

_GEOMETRY_RE = re.compile(r"^\d{2,5}x\d{2,5}[+-]\d{1,5}[+-]\d{1,5}$")


def data_dir() -> Path:
    """Local, per-user folder for settings and history (never uploaded)."""
    override = os.environ.get("NETMETER_HOME", "").strip()
    if override:
        path = Path(override).expanduser()
    else:
        base = os.environ.get("APPDATA") or os.environ.get("LOCALAPPDATA")
        path = Path(base) / APP_FOLDER if base else Path.home() / f".{APP_FOLDER.lower()}"
    try:
        path.mkdir(parents=True, exist_ok=True)
    except OSError:
        path = Path(tempfile.gettempdir()) / APP_FOLDER
        path.mkdir(parents=True, exist_ok=True)
    return path


def settings_path() -> Path:
    return data_dir() / SETTINGS_FILE


def history_path() -> Path:
    return data_dir() / HISTORY_FILE


def log_path() -> Path:
    return data_dir() / LOG_FILE


def icon_path() -> Path:
    return data_dir() / ICON_FILE


DEFAULT_INTERVAL = 1.0
VALID_INTERVALS = (0.5, 1.0, 2.0, 5.0)
CAP_PRESETS_MB = (100, 200, 500, 1024)
MAX_CAP_BYTES = 10 * 1024 ** 4  # 10 TB


class Settings:
    """Small validated settings container backed by a JSON file."""

    _BOOL_FIELDS = (
        "auto_nic",
        "cap_enabled",
        "minimize_to_tray",
        "close_to_tray",
        "start_minimized",
        "autostart",
        "notify_sound",
    )

    def __init__(self, data: dict[str, Any] | None = None) -> None:
        data = data or {}
        self.nic: str | None = data.get("nic") if isinstance(data.get("nic"), str) else None
        self.auto_nic = self._as_bool(data.get("auto_nic"), True)
        self.interval = self._as_interval(data.get("interval"), DEFAULT_INTERVAL)
        self.cap_bytes = self._as_cap(data.get("cap_bytes"))
        self.cap_scope = data.get("cap_scope") if data.get("cap_scope") in ("today", "session") else "today"
        self.cap_enabled = self._as_bool(data.get("cap_enabled"), self.cap_bytes > 0)
        self.minimize_to_tray = self._as_bool(data.get("minimize_to_tray"), True)
        self.close_to_tray = self._as_bool(data.get("close_to_tray"), True)
        self.start_minimized = self._as_bool(data.get("start_minimized"), False)
        self.autostart = self._as_bool(data.get("autostart"), False)
        self.notify_sound = self._as_bool(data.get("notify_sound"), True)
        self.chart_seconds = self._as_int(data.get("chart_seconds"), 60, 20, 180)
        self.history_days = self._as_int(data.get("history_days"), 365, 30, 3650)
        geometry = data.get("geometry")
        self.geometry = geometry if isinstance(geometry, str) and _GEOMETRY_RE.match(geometry) else ""

    @staticmethod
    def _as_bool(value: Any, default: bool) -> bool:
        if isinstance(value, bool):
            return value
        if isinstance(value, (int, float)):
            return bool(value)
        if isinstance(value, str):
            return value.strip().lower() in ("1", "true", "yes", "on")
        return default

    @staticmethod
    def _as_int(value: Any, default: int, low: int, high: int) -> int:
        try:
            number = int(value)
        except (TypeError, ValueError):
            return default
        return max(low, min(high, number))

    @staticmethod
    def _as_interval(value: Any, default: float) -> float:
        try:
            number = float(value)
        except (TypeError, ValueError):
            return default
        if number < 0.25 or number > 10.0:
            return default
        return number

    @staticmethod
    def _as_cap(value: Any) -> int:
        try:
            number = int(value)
        except (TypeError, ValueError):
            return 0
        return max(0, min(MAX_CAP_BYTES, number))

    def to_dict(self) -> dict[str, Any]:
        return {
            "version": 1,
            "nic": self.nic,
            "auto_nic": self.auto_nic,
            "interval": self.interval,
            "cap_bytes": self.cap_bytes,
            "cap_scope": self.cap_scope,
            "cap_enabled": self.cap_enabled,
            "minimize_to_tray": self.minimize_to_tray,
            "close_to_tray": self.close_to_tray,
            "start_minimized": self.start_minimized,
            "autostart": self.autostart,
            "notify_sound": self.notify_sound,
            "chart_seconds": self.chart_seconds,
            "history_days": self.history_days,
            "geometry": self.geometry,
        }

    def save(self, path: Path | None = None) -> bool:
        target = Path(path) if path else settings_path()
        try:
            target.parent.mkdir(parents=True, exist_ok=True)
            fd, tmp_name = tempfile.mkstemp(
                prefix=".settings-", suffix=".tmp", dir=str(target.parent)
            )
            try:
                with os.fdopen(fd, "w", encoding="utf-8") as handle:
                    json.dump(self.to_dict(), handle, ensure_ascii=False, indent=2)
                    handle.flush()
                    os.fsync(handle.fileno())
                os.replace(tmp_name, target)
            except BaseException:
                try:
                    os.unlink(tmp_name)
                except OSError:
                    pass
                raise
            return True
        except OSError as exc:
            log.warning("Could not save settings to %s: %s", target, exc)
            return False

    @classmethod
    def load(cls, path: Path | None = None) -> "Settings":
        target = Path(path) if path else settings_path()
        try:
            with open(target, "r", encoding="utf-8") as handle:
                raw = json.load(handle)
            if not isinstance(raw, dict):
                raise ValueError("settings root must be an object")
            return cls(raw)
        except FileNotFoundError:
            return cls()
        except (OSError, ValueError, TypeError) as exc:
            log.warning("Settings file is unreadable (%s); using defaults", exc)
            try:
                target.replace(target.with_suffix(".bad"))
            except OSError:
                pass
            return cls()
