"""Local usage history: totals per day plus lifetime counters."""

from __future__ import annotations

import csv
import datetime as dt
import json
import logging
import os
import tempfile
import threading
from pathlib import Path
from typing import Any

from . import utils
from .config import history_path

log = logging.getLogger(__name__)


class UsageStore:
    """Thread-safe, crash-tolerant store for downloaded/uploaded byte totals.

    Everyday totals are keyed by the local calendar date (``YYYY-MM-DD``) so a
    restart of the app continues where it left off. Only local JSON is used.
    """

    def __init__(self, path: Path | str | None = None) -> None:
        self.path = Path(path) if path else history_path()
        self._lock = threading.RLock()
        self.days: dict[str, dict[str, int]] = {}
        self.totals: dict[str, int] = {"down": 0, "up": 0}
        self._dirty = False
        self._load()

    # ------------------------------------------------------------------ load
    def _load(self) -> None:
        try:
            with open(self.path, "r", encoding="utf-8") as handle:
                raw = json.load(handle)
        except FileNotFoundError:
            return
        except (OSError, ValueError) as exc:
            log.warning("History file unreadable (%s); starting a new one", exc)
            try:
                self.path.replace(self.path.with_suffix(".bad"))
            except OSError:
                pass
            return
        if not isinstance(raw, dict):
            return
        totals = raw.get("totals")
        if isinstance(totals, dict):
            self.totals["down"] = max(0, utils.safe_int(totals.get("down")))
            self.totals["up"] = max(0, utils.safe_int(totals.get("up")))
        days = raw.get("days")
        if isinstance(days, dict):
            for key, value in days.items():
                if not isinstance(value, dict) or utils.parse_day_key(key) is None:
                    continue
                self.days[key] = {
                    "down": max(0, utils.safe_int(value.get("down"))),
                    "up": max(0, utils.safe_int(value.get("up"))),
                }

    # ------------------------------------------------------------------- add
    def add(self, down: int, up: int, day: str | None = None) -> None:
        down = max(0, int(down))
        up = max(0, int(up))
        if not down and not up:
            return
        key = day or dt.date.today().isoformat()
        with self._lock:
            bucket = self.days.setdefault(key, {"down": 0, "up": 0})
            bucket["down"] += down
            bucket["up"] += up
            self.totals["down"] += down
            self.totals["up"] += up
            self._dirty = True

    # --------------------------------------------------------------- queries
    def today(self) -> dict[str, int]:
        key = dt.date.today().isoformat()
        with self._lock:
            bucket = self.days.get(key, {"down": 0, "up": 0})
            return {"down": bucket["down"], "up": bucket["up"]}

    def lifetime(self) -> dict[str, int]:
        with self._lock:
            return dict(self.totals)

    def last_days(self, days: int = 7) -> dict[str, int]:
        """Sum of the last *days* calendar days (today included)."""
        today = dt.date.today()
        total = {"down": 0, "up": 0}
        with self._lock:
            for offset in range(max(1, days)):
                key = (today - dt.timedelta(days=offset)).isoformat()
                bucket = self.days.get(key)
                if bucket:
                    total["down"] += bucket["down"]
                    total["up"] += bucket["up"]
        return total

    def recent(self, limit: int = 30, include_empty_today: bool = True) -> list[dict[str, Any]]:
        """Newest-first list of days (only days with traffic, plus today)."""
        today = dt.date.today().isoformat()
        with self._lock:
            rows = [
                {
                    "key": key,
                    "date": utils.parse_day_key(key),
                    "down": bucket["down"],
                    "up": bucket["up"],
                    "total": bucket["down"] + bucket["up"],
                }
                for key, bucket in self.days.items()
            ]
        rows.sort(key=lambda row: row["key"], reverse=True)
        rows = [row for row in rows if row["total"] > 0 or (include_empty_today and row["key"] == today)]
        if include_empty_today and not any(row["key"] == today for row in rows):
            today_date = dt.date.today()
            rows.insert(0, {"key": today, "date": today_date, "down": 0, "up": 0, "total": 0})
        return rows[: max(1, limit)]

    # ------------------------------------------------------------------ edits
    def reset_today(self) -> None:
        key = dt.date.today().isoformat()
        with self._lock:
            bucket = self.days.get(key)
            if bucket:
                self.totals["down"] = max(0, self.totals["down"] - bucket["down"])
                self.totals["up"] = max(0, self.totals["up"] - bucket["up"])
            self.days[key] = {"down": 0, "up": 0}
            self._dirty = True

    def clear(self) -> None:
        with self._lock:
            self.days.clear()
            self.totals = {"down": 0, "up": 0}
            self._dirty = True

    def prune(self, keep_days: int = 365) -> None:
        cutoff = dt.date.today() - dt.timedelta(days=max(30, keep_days))
        with self._lock:
            stale = [
                key
                for key in self.days
                if (parsed := utils.parse_day_key(key)) is not None and parsed < cutoff
            ]
            for key in stale:
                del self.days[key]
            if stale:
                self._dirty = True

    # ------------------------------------------------------------------ save
    def save(self, force: bool = False) -> bool:
        with self._lock:
            if not self._dirty and not force:
                return True
            payload = {
                "version": 1,
                "updated": dt.datetime.now().isoformat(timespec="seconds"),
                "totals": dict(self.totals),
                "days": {key: dict(value) for key, value in self.days.items()},
            }
            dirty_before = self._dirty
            self._dirty = False
        try:
            self.path.parent.mkdir(parents=True, exist_ok=True)
            fd, tmp_name = tempfile.mkstemp(
                prefix=".usage-", suffix=".tmp", dir=str(self.path.parent)
            )
            try:
                with os.fdopen(fd, "w", encoding="utf-8") as handle:
                    json.dump(payload, handle, ensure_ascii=False, separators=(",", ":"))
                    handle.flush()
                    os.fsync(handle.fileno())
                os.replace(tmp_name, self.path)
            except BaseException:
                try:
                    os.unlink(tmp_name)
                except OSError:
                    pass
                raise
            return True
        except OSError as exc:
            log.warning("Could not save history: %s", exc)
            with self._lock:
                self._dirty = self._dirty or dirty_before
            return False

    # ----------------------------------------------------------------- export
    def export_csv(self, target: Path | str) -> int:
        rows = sorted(
            (
                (key, bucket["down"], bucket["up"])
                for key, bucket in self.days.items()
                if bucket["down"] or bucket["up"]
            ),
            key=lambda item: item[0],
            reverse=True,
        )
        try:
            with open(target, "w", encoding="utf-8-sig", newline="") as handle:
                writer = csv.writer(handle)
                writer.writerow(
                    [
                        "تاریخ شمسی",
                        "تاریخ میلادی",
                        "دانلود (بایت)",
                        "آپلود (بایت)",
                        "مجموع (بایت)",
                        "دانلود",
                        "آپلود",
                    ]
                )
                for key, down, up in rows:
                    writer.writerow(
                        [
                            utils.fa_date(key),
                            key,
                            down,
                            up,
                            down + up,
                            utils.fmt_bytes(down),
                            utils.fmt_bytes(up),
                        ]
                    )
            return len(rows)
        except OSError as exc:
            log.warning("CSV export failed: %s", exc)
            raise
