"""Windows "run at login" support via HKCU Run key."""

from __future__ import annotations

import logging
import os
import sys
from pathlib import Path

log = logging.getLogger(__name__)

RUN_KEY = r"Software\Microsoft\Windows\CurrentVersion\Run"
VALUE_NAME = "NetMeter"


def _launch_command() -> str:
    executable = sys.executable
    if getattr(sys, "frozen", False):
        return f'"{executable}" --minimized'
    script = Path(__file__).resolve().parent.parent / "main.py"
    pythonw = Path(executable).with_name("pythonw.exe")
    if pythonw.exists():
        executable = str(pythonw)
    return f'"{executable}" "{script}" --minimized'


def is_enabled() -> bool:
    try:
        import winreg

        with winreg.OpenKey(winreg.HKEY_CURRENT_USER, RUN_KEY) as key:
            value, _ = winreg.QueryValueEx(key, VALUE_NAME)
        return bool(value)
    except (OSError, ImportError):
        return False


def set_enabled(enabled: bool) -> bool:
    try:
        import winreg

        with winreg.OpenKey(
            winreg.HKEY_CURRENT_USER, RUN_KEY, 0, winreg.KEY_SET_VALUE
        ) as key:
            if enabled:
                winreg.SetValueEx(
                    key, VALUE_NAME, 0, winreg.REG_SZ, _launch_command()
                )
            else:
                try:
                    winreg.DeleteValue(key, VALUE_NAME)
                except FileNotFoundError:
                    pass
        return True
    except (OSError, ImportError) as exc:
        log.warning("Could not update autostart registry value: %s", exc)
        return False


def launch_command() -> str:
    return _launch_command()
