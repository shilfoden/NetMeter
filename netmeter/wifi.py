"""Wi-Fi adapter discovery: SSID and signal strength.

Primary source is the native Windows WLAN API through ``ctypes`` (no external
tool, no console window, Unicode-correct).  ``netsh`` is used only as a
fallback when the WLAN service is unavailable.
"""

from __future__ import annotations

import ctypes
import locale
import logging
import re
import subprocess
import threading
import time
import uuid
from ctypes import wintypes
from dataclasses import dataclass

log = logging.getLogger(__name__)

_CREATE_NO_WINDOW = getattr(subprocess, "CREATE_NO_WINDOW", 0)
_NETWORK_KEY = (
    r"SYSTEM\CurrentControlSet\Control\Network"
    r"\{4D36E972-E325-11CE-BFC1-08002BE10318}"
)
_WLAN_OPCODE_CURRENT_CONNECTION = 7
_WLAN_STATE_CONNECTED = 1
_WIFI_NAME_HINTS = ("wi-fi", "wifi", "wlan", "wireless", "بیسیم")


@dataclass(frozen=True)
class WifiInfo:
    name: str
    ssid: str
    signal: int
    connected: bool


# --------------------------------------------------------------------------- #
# Windows structures
# --------------------------------------------------------------------------- #
class _GUID(ctypes.Structure):
    _fields_ = [
        ("Data1", wintypes.DWORD),
        ("Data2", wintypes.WORD),
        ("Data3", wintypes.WORD),
        ("Data4", wintypes.BYTE * 8),
    ]


class _DOT11_SSID(ctypes.Structure):
    _fields_ = [
        ("uSSIDLength", wintypes.ULONG),
        ("ucSSID", wintypes.BYTE * 32),
    ]


class _WLAN_ASSOCIATION_ATTRIBUTES(ctypes.Structure):
    _fields_ = [
        ("dot11Ssid", _DOT11_SSID),
        ("dot11BssType", wintypes.DWORD),
        ("dot11Bssid", wintypes.BYTE * 6),
        ("dot11PhyType", wintypes.DWORD),
        ("uDot11PhyIndex", wintypes.DWORD),
        ("wlanSignalQuality", wintypes.ULONG),
        ("ulRxRate", wintypes.ULONG),
        ("ulTxRate", wintypes.ULONG),
    ]


class _WLAN_SECURITY_ATTRIBUTES(ctypes.Structure):
    _fields_ = [
        ("bSecurityEnabled", wintypes.BOOL),
        ("bOneXEnabled", wintypes.BOOL),
        ("dot11AuthAlgorithm", wintypes.DWORD),
        ("dot11CipherAlgorithm", wintypes.DWORD),
    ]


class _WLAN_CONNECTION_ATTRIBUTES(ctypes.Structure):
    _fields_ = [
        ("isState", wintypes.DWORD),
        ("wlanConnectionMode", wintypes.DWORD),
        ("strProfileName", wintypes.WCHAR * 256),
        ("wlanAssociationAttributes", _WLAN_ASSOCIATION_ATTRIBUTES),
        ("wlanSecurityAttributes", _WLAN_SECURITY_ATTRIBUTES),
    ]


class _WLAN_INTERFACE_INFO(ctypes.Structure):
    _fields_ = [
        ("InterfaceGuid", _GUID),
        ("strInterfaceDescription", wintypes.WCHAR * 256),
        ("isState", wintypes.DWORD),
    ]


class _WLAN_INTERFACE_INFO_LIST(ctypes.Structure):
    _fields_ = [
        ("dwNumberOfItems", wintypes.DWORD),
        ("dwIndex", wintypes.DWORD),
        ("InterfaceInfo", _WLAN_INTERFACE_INFO * 1),
    ]


# --------------------------------------------------------------------------- #
# Native API loader
# --------------------------------------------------------------------------- #
_api_lock = threading.Lock()
_api_cache: dict | None | bool = None


def _load_api() -> dict | None:
    global _api_cache
    with _api_lock:
        if _api_cache is not None:
            return _api_cache or None
        try:
            lib = ctypes.WinDLL("wlanapi.dll")  # type: ignore[attr-defined]
            open_handle = lib.WlanOpenHandle
            open_handle.argtypes = [
                wintypes.DWORD,
                ctypes.c_void_p,
                ctypes.POINTER(wintypes.DWORD),
                ctypes.POINTER(wintypes.HANDLE),
            ]
            open_handle.restype = wintypes.DWORD

            enum_interfaces = lib.WlanEnumInterfaces
            enum_interfaces.argtypes = [
                wintypes.HANDLE,
                ctypes.c_void_p,
                ctypes.POINTER(ctypes.POINTER(_WLAN_INTERFACE_INFO_LIST)),
            ]
            enum_interfaces.restype = wintypes.DWORD

            query_interface = lib.WlanQueryInterface
            query_interface.argtypes = [
                wintypes.HANDLE,
                ctypes.POINTER(_GUID),
                wintypes.DWORD,
                ctypes.c_void_p,
                ctypes.POINTER(wintypes.DWORD),
                ctypes.POINTER(ctypes.c_void_p),
                ctypes.POINTER(wintypes.DWORD),
            ]
            query_interface.restype = wintypes.DWORD

            free_memory = lib.WlanFreeMemory
            free_memory.argtypes = [ctypes.c_void_p]
            free_memory.restype = None

            close_handle = lib.WlanCloseHandle
            close_handle.argtypes = [wintypes.HANDLE, ctypes.c_void_p]
            close_handle.restype = wintypes.DWORD

            _api_cache = {
                "open": open_handle,
                "enum": enum_interfaces,
                "query": query_interface,
                "free": free_memory,
                "close": close_handle,
            }
        except (OSError, AttributeError) as exc:
            log.info("WLAN API unavailable: %s", exc)
            _api_cache = False
        return _api_cache or None


def _decode_ssid(raw: bytes) -> str:
    if not raw:
        return ""
    for encoding in ("utf-8", "mbcs", "cp1256", "latin-1"):
        try:
            text = raw.decode(encoding)
        except (UnicodeDecodeError, LookupError):
            continue
        if "\ufffd" not in text:
            return text.strip("\x00").strip()
    return raw.decode("latin-1", "replace").strip("\x00").strip()


def _query_native() -> dict[str, tuple[str, int, bool]]:
    """Return ``{guid: (ssid, signal, connected)}`` from the WLAN service."""
    api = _load_api()
    if not api:
        return {}
    handle = wintypes.HANDLE()
    negotiated = wintypes.DWORD()
    if api["open"](2, None, ctypes.byref(negotiated), ctypes.byref(handle)) != 0:
        return {}
    result: dict[str, tuple[str, int, bool]] = {}
    try:
        interface_list = ctypes.POINTER(_WLAN_INTERFACE_INFO_LIST)()
        if api["enum"](handle, None, ctypes.byref(interface_list)) != 0 or not interface_list:
            return {}
        try:
            count = int(interface_list.contents.dwNumberOfItems)
            if count <= 0:
                return {}
            offset = _WLAN_INTERFACE_INFO_LIST.InterfaceInfo.offset
            base = ctypes.addressof(interface_list.contents)
            items = (_WLAN_INTERFACE_INFO * count).from_address(base + offset)
            for item in items:
                try:
                    guid = "{" + str(uuid.UUID(bytes_le=bytes(item.InterfaceGuid))).upper() + "}"
                except (ValueError, TypeError):
                    continue
                ssid = ""
                signal = 0
                connected = int(item.isState) == _WLAN_STATE_CONNECTED
                if connected:
                    data = ctypes.c_void_p()
                    size = wintypes.DWORD()
                    opcode = wintypes.DWORD()
                    status = api["query"](
                        handle,
                        ctypes.byref(item.InterfaceGuid),
                        _WLAN_OPCODE_CURRENT_CONNECTION,
                        None,
                        ctypes.byref(size),
                        ctypes.byref(data),
                        ctypes.byref(opcode),
                    )
                    if status == 0 and data:
                        try:
                            attrs = ctypes.cast(
                                data, ctypes.POINTER(_WLAN_CONNECTION_ATTRIBUTES)
                            ).contents
                            assoc = attrs.wlanAssociationAttributes
                            length = min(32, int(assoc.dot11Ssid.uSSIDLength))
                            raw_ssid = bytes(assoc.dot11Ssid.ucSSID[:length])
                            ssid = _decode_ssid(raw_ssid)
                            signal = int(assoc.wlanSignalQuality)
                        except (ValueError, OSError):
                            pass
                        finally:
                            api["free"](ctypes.cast(data, ctypes.c_void_p))
                result[guid] = (ssid, signal, connected)
        finally:
            api["free"](ctypes.cast(interface_list, ctypes.c_void_p))
    except (OSError, ValueError, ctypes.ArgumentError) as exc:
        log.debug("WLAN query failed: %s", exc)
        return {}
    finally:
        api["close"](handle, None)
    return result


# --------------------------------------------------------------------------- #
# GUID -> friendly adapter name (same name psutil reports)
# --------------------------------------------------------------------------- #
_name_cache: dict[str, str] = {}
_name_cache_at = 0.0
_name_lock = threading.Lock()


def _friendly_names() -> dict[str, str]:
    global _name_cache, _name_cache_at
    with _name_lock:
        if _name_cache and time.monotonic() - _name_cache_at < 60:
            return _name_cache
        mapping: dict[str, str] = {}
        try:
            import winreg

            with winreg.OpenKey(winreg.HKEY_LOCAL_MACHINE, _NETWORK_KEY) as root:
                for index in range(winreg.QueryInfoKey(root)[0]):
                    guid = winreg.EnumKey(root, index)
                    if not guid.startswith("{"):
                        continue
                    try:
                        with winreg.OpenKey(root, guid + r"\Connection") as connection:
                            name, _ = winreg.QueryValueEx(connection, "Name")
                            if isinstance(name, str) and name.strip():
                                mapping[guid.upper()] = name.strip()
                    except OSError:
                        continue
        except (OSError, ImportError) as exc:
            log.debug("Adapter name lookup failed: %s", exc)
        _name_cache = mapping
        _name_cache_at = time.monotonic()
        return mapping


# --------------------------------------------------------------------------- #
# Fallback: netsh parsing
# --------------------------------------------------------------------------- #
def _decode_best(data: bytes) -> str:
    candidates: list[str] = []
    for encoding in ("utf-8", "oem", "mbcs", locale.getpreferredencoding(False), "cp1256"):
        try:
            candidates.append(data.decode(encoding, "replace"))
        except (LookupError, UnicodeDecodeError):
            continue
    if not candidates:
        return data.decode("latin-1", "replace")
    return min(candidates, key=lambda text: text.count("\ufffd"))


def _netsh_map() -> dict[str, WifiInfo]:
    try:
        completed = subprocess.run(
            ["netsh", "wlan", "show", "interfaces"],
            capture_output=True,
            timeout=5,
            creationflags=_CREATE_NO_WINDOW,
        )
    except (OSError, subprocess.SubprocessError) as exc:
        log.debug("netsh failed: %s", exc)
        return {}
    if completed.returncode != 0 or not completed.stdout:
        return {}
    text = _decode_best(completed.stdout)
    result: dict[str, WifiInfo] = {}
    for block in re.split(r"\r?\n\s*\r?\n", text):
        fields: dict[str, str] = {}
        for line in block.splitlines():
            if ":" not in line:
                continue
            key, _, value = line.partition(":")
            fields[key.strip().lower()] = value.strip()
        name = fields.get("name") or fields.get("نام")
        if not name:
            continue
        ssid = fields.get("ssid", "")
        signal = 0
        raw_signal = fields.get("signal") or fields.get("سیگنال") or ""
        match = re.search(r"(\d+)", raw_signal)
        if match:
            signal = int(match.group(1))
        state = (fields.get("state") or fields.get("وضعیت") or "").lower()
        connected = bool(ssid) or "connected" in state or "متصل" in state
        result[name] = WifiInfo(
            name=name,
            ssid=ssid if connected else "",
            signal=signal if connected else 0,
            connected=connected and bool(ssid),
        )
    return result


# --------------------------------------------------------------------------- #
# Public helpers
# --------------------------------------------------------------------------- #
def get_wifi_map() -> dict[str, WifiInfo]:
    """Map friendly adapter name -> :class:`WifiInfo` (empty on failure)."""
    mapping: dict[str, WifiInfo] = {}
    native = _query_native()
    if native:
        friendly = _friendly_names()
        for guid, (ssid, signal, connected) in native.items():
            name = friendly.get(guid)
            if not name:
                continue
            mapping[name] = WifiInfo(
                name=name,
                ssid=ssid if connected else "",
                signal=max(0, min(100, signal)) if connected else 0,
                connected=connected,
            )
    if not mapping:
        mapping = _netsh_map()
    return mapping


def looks_wifi(name: str) -> bool:
    lowered = (name or "").lower()
    return any(hint in lowered for hint in _WIFI_NAME_HINTS)
