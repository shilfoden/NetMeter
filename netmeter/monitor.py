"""Network sampling engine (psutil based).

Speeds are derived from differences of the per-interface byte counters over
measured wall-clock intervals, which keeps them accurate even if the sampler
thread is delayed.  Totals are summed from those same deltas, so they match
what the UI displays.
"""

from __future__ import annotations

import logging
import math
import threading
import time
from collections import deque
from dataclasses import dataclass, replace

import psutil

from . import wifi
from .config import Settings
from .storage import UsageStore

log = logging.getLogger(__name__)

_MAX_HISTORY = 900
_VIRTUAL_HINTS = (
    "vethernet",
    "virtual",
    "vmware",
    "vbox",
    "hyper-v",
    "loopback",
    "pseudo",
    "teredo",
    "isatap",
    "bluetooth",
    "npcap",
    "tap-windows",
    "wireguard",
    "zerotier",
    "wsl",
    "docker",
    "nordlynx",
)
_LOOPBACK_HINTS = ("loopback", "pseudo-interface", "pseudo interface")


@dataclass(frozen=True)
class InterfaceInfo:
    name: str
    is_up: bool
    speed_mbps: int = 0
    ssid: str = ""
    signal: int = 0
    is_wifi: bool = False
    virtual: bool = False

    def label(self) -> str:
        parts = [self.name]
        if self.ssid:
            parts.append(self.ssid)
        if self.is_up:
            parts.append("وصل")
        else:
            parts.append("قطع")
        return " — ".join(parts)


@dataclass(frozen=True)
class Snapshot:
    ts: float = 0.0
    interval: float = 1.0
    nic: str | None = None
    nic_label: str = "در حال شناسایی…"
    ssid: str = ""
    signal: int = 0
    is_wifi: bool = False
    nic_up: bool = False
    auto: bool = True
    down_speed: float = 0.0
    up_speed: float = 0.0
    session_down: int = 0
    session_up: int = 0
    today_down: int = 0
    today_up: int = 0
    lifetime_down: int = 0
    lifetime_up: int = 0
    uptime: float = 0.0
    session_uptime: float = 0.0
    interval_changed: bool = False
    error: str = ""

    @property
    def session_total(self) -> int:
        return self.session_down + self.session_up

    @property
    def today_total(self) -> int:
        return self.today_down + self.today_up

    @property
    def lifetime_total(self) -> int:
        return self.lifetime_down + self.lifetime_up


class Monitor:
    """Background sampler.  One instance per application."""

    def __init__(
        self,
        store: UsageStore,
        settings: Settings,
        demo: bool = False,
    ) -> None:
        self.store = store
        self.settings = settings
        self.demo = demo

        self._lock = threading.RLock()
        self._stop = threading.Event()
        self._wake = threading.Event()
        self._thread: threading.Thread | None = None

        self._interval = settings.interval
        self._auto = settings.auto_nic
        self._manual_nic = settings.nic
        self._nic: str | None = None

        self._interfaces: list[InterfaceInfo] = []
        self._next_interface_refresh = 0.0
        self._next_wifi_refresh = 0.0

        self._prev_counters: dict[str, tuple[int, int, float]] = {}
        self._nic_rates: dict[str, tuple[float, float]] = {}
        self._ema_down = 0.0
        self._ema_up = 0.0
        self._last_sample_at = 0.0
        self._last_rates: tuple[float, float] = (0.0, 0.0)
        self._switch_votes = 0
        self._error = ""

        self._session_down = 0
        self._session_up = 0
        self._session_started = time.time()
        self._started_at = time.time()

        self._history: deque[tuple[float, float, float]] = deque(maxlen=_MAX_HISTORY)
        self._demo_start = time.monotonic()
        self._demo_counters = {"recv": 0, "sent": 0}

        self._snapshot = Snapshot(interval=self._interval, auto=self._auto)
        if demo:
            self._interfaces = [
                InterfaceInfo("Wi-Fi", True, 433, "NetMeter Demo", 82, True, False),
                InterfaceInfo("Ethernet", True, 1000, "", 0, False, False),
                InterfaceInfo("Local Area Connection* 10", False, 0, "", 0, True, True),
            ]
            self._nic = "Wi-Fi"
            self._snapshot = Snapshot(
                interval=self._interval,
                nic="Wi-Fi",
                nic_label="Wi-Fi",
                ssid="NetMeter Demo",
                signal=82,
                is_wifi=True,
                nic_up=True,
                auto=True,
            )

    # -------------------------------------------------------------- lifecycle
    def start(self) -> None:
        with self._lock:
            if self._thread and self._thread.is_alive():
                return
            self._stop.clear()
            self._thread = threading.Thread(
                target=self._run, name="netmeter-sampler", daemon=True
            )
            self._thread.start()

    def stop(self, timeout: float = 3.0) -> None:
        self._stop.set()
        self._wake.set()
        thread = self._thread
        if thread and thread.is_alive():
            thread.join(timeout=timeout)

    @property
    def running(self) -> bool:
        thread = self._thread
        return bool(thread and thread.is_alive())

    # ------------------------------------------------------------------- state
    def snapshot(self) -> Snapshot:
        with self._lock:
            return self._snapshot

    def interfaces(self, refresh: bool = False) -> list[InterfaceInfo]:
        if refresh:
            self._refresh_interfaces(force=True)
        with self._lock:
            return list(self._interfaces)

    def history(self, seconds: float = 60.0) -> list[tuple[float, float, float]]:
        with self._lock:
            data = list(self._history)
        if not data:
            return []
        points = max(20, int(seconds / max(0.25, self._interval)) + 1)
        return data[-min(points, len(data)):]

    def set_interval(self, interval: float) -> None:
        with self._lock:
            interval = max(0.25, min(10.0, float(interval)))
            if abs(interval - self._interval) < 1e-9:
                return
            self._interval = interval
            self._ema_down = 0.0
            self._ema_up = 0.0
        self._wake.set()

    def set_nic(self, name: str | None, auto: bool = False) -> None:
        with self._lock:
            self._auto = bool(auto)
            self._manual_nic = name
            self._nic = None if self._auto else name
            self._prev_counters.clear()
            self._nic_rates.clear()
            self._ema_down = 0.0
            self._ema_up = 0.0
            if self._auto:
                self._nic = self._pick_auto()
        self._wake.set()

    def set_auto(self, auto: bool = True) -> None:
        self.set_nic(None, auto=auto)

    def reset_session(self) -> None:
        with self._lock:
            self._session_down = 0
            self._session_up = 0
            self._session_started = time.time()
            self._ema_down = 0.0
            self._ema_up = 0.0
            self._history.clear()
            self._snapshot = replace(
                self._snapshot,
                session_down=0,
                session_up=0,
                session_uptime=0.0,
                down_speed=0.0,
                up_speed=0.0,
            )
        self._wake.set()

    # ------------------------------------------------------------------ thread
    def _run(self) -> None:
        while not self._stop.is_set():
            started = time.monotonic()
            try:
                self._sample()
            except Exception:  # pragma: no cover - defensive
                log.exception("Unhandled sampling error")
                with self._lock:
                    self._error = "خطای غیرمنتظره در نمونه‌برداری"
            elapsed = time.monotonic() - started
            wait = max(0.05, self._interval - elapsed)
            if self._wake.wait(wait):
                self._wake.clear()
                if self._stop.is_set():
                    break

    # ------------------------------------------------------------------ sample
    def _sample(self) -> None:
        if self.demo:
            self._sample_demo()
            return

        now = time.monotonic()
        try:
            if now >= self._next_interface_refresh:
                self._refresh_interfaces()
                self._next_interface_refresh = now + 5.0
            counters = psutil.net_io_counters(pernic=True)
        except Exception as exc:  # psutil raises various OSErrors
            log.warning("Could not read network counters: %s", exc)
            with self._lock:
                self._error = "خواندن آمار شبکه ناموفق بود"
            self._publish()
            return
        with self._lock:
            self._error = ""

            if self._auto:
                selected = self._resolve_auto()
            else:
                selected = self._manual_nic
            self._nic = selected

            rates: dict[str, tuple[float, float]] = {}
            deltas: dict[str, tuple[int, int]] = {}
            max_gap = max(5.0, self._interval * 4)
            for name, record in counters.items():
                previous = self._prev_counters.get(name)
                if previous is not None:
                    dt = now - previous[2]
                    if 0.02 < dt <= max_gap:
                        d_recv = record.bytes_recv - previous[0]
                        d_sent = record.bytes_sent - previous[1]
                        if d_recv >= 0 and d_sent >= 0:
                            rates[name] = (d_recv / dt, d_sent / dt)
                            deltas[name] = (d_recv, d_sent)
                self._prev_counters[name] = (
                    record.bytes_recv,
                    record.bytes_sent,
                    now,
                )
            self._nic_rates = rates
            for name in list(self._prev_counters):
                if name not in counters:
                    self._prev_counters.pop(name, None)

            down_rate_raw, up_rate_raw = rates.get(selected or "", (0.0, 0.0))
            delta_down, delta_up = deltas.get(selected or "", (0, 0))

            if delta_down or delta_up:
                self._session_down += delta_down
                self._session_up += delta_up
                self.store.add(delta_down, delta_up)

            self._apply_ema(down_rate_raw, up_rate_raw, now)
            self._maybe_auto_switch(selected)

        self._publish()

    def _apply_ema(self, down: float, up: float, now: float) -> None:
        if self._last_sample_at and now - self._last_sample_at > 5 * self._interval:
            self._ema_down = down
            self._ema_up = up
        else:
            alpha = 0.45
            self._ema_down = alpha * down + (1 - alpha) * self._ema_down
            self._ema_up = alpha * up + (1 - alpha) * self._ema_up
        self._last_sample_at = now

    def _publish(self) -> None:
        display_down = max(0.0, self._ema_down)
        display_up = max(0.0, self._ema_up)
        wall_now = time.time()
        with self._lock:
            history_append = (wall_now, display_down, display_up)
            self._history.append(history_append)
            today = self.store.today()
            lifetime = self.store.lifetime()
            info = self._find_interface(self._nic)
            label = info.name if info else (self._nic or "بدون اتصال")
            snapshot = Snapshot(
                ts=wall_now,
                interval=self._interval,
                nic=self._nic,
                nic_label=label,
                ssid=info.ssid if info else "",
                signal=info.signal if info else 0,
                is_wifi=info.is_wifi if info else False,
                nic_up=bool(info and info.is_up),
                auto=self._auto,
                down_speed=display_down,
                up_speed=display_up,
                session_down=self._session_down,
                session_up=self._session_up,
                today_down=today["down"],
                today_up=today["up"],
                lifetime_down=lifetime["down"],
                lifetime_up=lifetime["up"],
                uptime=max(0.0, time.time() - self._started_at),
                session_uptime=max(0.0, time.time() - self._session_started),
                error=self._error,
            )
            self._snapshot = snapshot
        self._last_rates = (display_down, display_up)

    # -------------------------------------------------------------- interfaces
    def _refresh_interfaces(self, force: bool = False) -> None:
        now = time.monotonic()
        wifi_map: dict[str, wifi.WifiInfo] = {}
        if self.demo:
            wifi_map = {
                "Wi-Fi": wifi.WifiInfo("Wi-Fi", "NetMeter Demo", 82, True)
            }
        elif force or now >= self._next_wifi_refresh:
            wifi_map = wifi.get_wifi_map()
            self._next_wifi_refresh = now + 10.0
        else:
            for info in self._interfaces:
                if info.ssid:
                    wifi_map[info.name] = wifi.WifiInfo(
                        info.name, info.ssid, info.signal, True
                    )
        try:
            stats = psutil.net_if_stats()
        except Exception as exc:
            log.debug("Interface stats unavailable: %s", exc)
            stats = {}
        interfaces: list[InterfaceInfo] = []
        for name, stat in stats.items():
            lowered = name.lower()
            if any(hint in lowered for hint in _LOOPBACK_HINTS):
                continue
            wifi_info = wifi_map.get(name)
            is_wifi = wifi_info is not None or wifi.looks_wifi(name)
            interfaces.append(
                InterfaceInfo(
                    name=name,
                    is_up=bool(stat.isup),
                    speed_mbps=int(stat.speed or 0),
                    ssid=wifi_info.ssid if wifi_info else "",
                    signal=wifi_info.signal if wifi_info else 0,
                    is_wifi=is_wifi,
                    virtual=any(hint in lowered for hint in _VIRTUAL_HINTS),
                )
            )
        interfaces.sort(
            key=lambda item: (
                not item.ssid,
                not item.is_up,
                item.virtual,
                item.name.lower(),
            )
        )
        with self._lock:
            self._interfaces = interfaces

    def _find_interface(self, name: str | None) -> InterfaceInfo | None:
        if not name:
            return None
        for info in self._interfaces:
            if info.name == name:
                return info
        return None

    def _pick_auto(self) -> str | None:
        with self._lock:
            interfaces = list(self._interfaces)
        candidates = [item for item in interfaces if item.is_up and not item.virtual]
        if not candidates:
            candidates = [item for item in interfaces if item.is_up]
        if not candidates:
            candidates = interfaces
        if not candidates:
            return None

        def score(item: InterfaceInfo) -> tuple[float, int, int, int, int]:
            traffic = sum(self._nic_rates.get(item.name, (0.0, 0.0)))
            return (
                traffic,
                1 if item.ssid else 0,
                0 if item.virtual else 1,
                1 if item.is_wifi else 0,
                item.speed_mbps,
            )

        return max(candidates, key=score).name

    def _resolve_auto(self) -> str | None:
        current = self._find_interface(self._nic)
        if current is None or not current.is_up:
            self._switch_votes = 0
            picked = self._pick_auto()
            if picked != self._nic:
                self._ema_down = 0.0
                self._ema_up = 0.0
            return picked
        return self._nic

    def _maybe_auto_switch(self, selected: str | None) -> None:
        """Move to a clearly busier adapter (e.g. a phone hotspot) in auto mode."""
        if not self._auto or not selected:
            return
        current_rate = sum(self._nic_rates.get(selected, (0.0, 0.0)))
        best_name: str | None = None
        best_rate = 0.0
        for info in self._interfaces:
            if not info.is_up or info.virtual or info.name == selected:
                continue
            rate = sum(self._nic_rates.get(info.name, (0.0, 0.0)))
            if rate > best_rate:
                best_name, best_rate = info.name, rate
        if (
            best_name
            and best_rate > 256 * 1024
            and best_rate > current_rate * 3 + 64 * 1024
        ):
            self._switch_votes += 1
            if self._switch_votes >= 2:
                log.info("Auto-switching monitoring to %s", best_name)
                self._nic = best_name
                self._switch_votes = 0
                self._ema_down = 0.0
                self._ema_up = 0.0
        else:
            self._switch_votes = 0

    # -------------------------------------------------------------------- demo
    def _sample_demo(self) -> None:
        now = time.monotonic()
        elapsed = now - self._demo_start
        previous = self._prev_counters.get("demo")
        if previous is None:
            self._prev_counters["demo"] = (0, 0, now)
            self._publish()
            return
        dt = max(0.05, now - previous[2])
        down_rate = max(
            12_000.0,
            460_000
            + 330_000 * math.sin(elapsed / 5.2)
            + 110_000 * math.sin(elapsed / 1.6 + 1.1),
        )
        up_rate = max(
            4_000.0,
            62_000 + 34_000 * math.sin(elapsed / 4.3 + 2.2),
        )
        delta_down = int(down_rate * dt)
        delta_up = int(up_rate * dt)
        self._demo_counters["recv"] += delta_down
        self._demo_counters["sent"] += delta_up
        self._prev_counters["demo"] = (0, 0, now)
        with self._lock:
            self._nic = "Wi-Fi"
            self._auto = True
            self._session_down += delta_down
            self._session_up += delta_up
            self.store.add(delta_down, delta_up)
            self._apply_ema(down_rate, up_rate, now)
        self._publish()

    # ------------------------------------------------------------------ helpers
    def uptime(self) -> float:
        return max(0.0, time.time() - self._started_at)

    def rates(self) -> tuple[float, float]:
        with self._lock:
            return self._last_rates

    def nic_up(self) -> bool:
        snap = self.snapshot()
        return snap.nic_up
