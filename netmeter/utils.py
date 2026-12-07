"""Small helpers: Persian formatting, byte/speed units, Jalali dates."""

from __future__ import annotations

import datetime as _dt

_FA_TRANSLATION = str.maketrans(
    "0123456789.,%", "۰۱۲۳۴۵۶۷۸۹٫٬٪"
)
_EN_TRANSLATION = str.maketrans(
    "۰۱۲۳۴۵۶۷۸۹٫٬٪", "0123456789.,%"
)

_WEEKDAYS_FA = (
    "دوشنبه",
    "سه‌شنبه",
    "چهارشنبه",
    "پنجشنبه",
    "جمعه",
    "شنبه",
    "یکشنبه",
)
_MONTHS_FA = (
    "فروردین",
    "اردیبهشت",
    "خرداد",
    "تیر",
    "مرداد",
    "شهریور",
    "مهر",
    "آبان",
    "آذر",
    "دی",
    "بهمن",
    "اسفند",
)


def fa(value: object) -> str:
    """Convert Latin digits and separators in *value* to Persian ones."""
    return str(value).translate(_FA_TRANSLATION)


def to_ascii_digits(value: str) -> str:
    """Convert Persian/Arabic digits in a user-entered string to Latin digits."""
    text = str(value).replace("٠", "0").replace("١", "1").replace("٢", "2")
    text = text.replace("٣", "3").replace("٤", "4").replace("٥", "5")
    text = text.replace("٦", "6").replace("٧", "7").replace("٨", "8")
    text = text.replace("٩", "9").replace("،", ",")
    return text.translate(_EN_TRANSLATION)


def _trim_zeros(text: str) -> str:
    if "." in text:
        text = text.rstrip("0").rstrip(".")
    return text or "0"


def fmt_bytes(num: object, decimals: int | None = None) -> str:
    """Format a byte count with a Persian number and a suitable unit."""
    try:
        value = max(0.0, float(num or 0))
    except (TypeError, ValueError):
        value = 0.0
    units = ("B", "KB", "MB", "GB", "TB")
    index = 0
    while value >= 1024.0 and index < len(units) - 1:
        value /= 1024.0
        index += 1
    if decimals is None:
        decimals = 0 if index == 0 else (1 if index == 1 else 2)
    text = _trim_zeros(f"{value:,.{decimals}f}")
    return f"{fa(text)} {units[index]}"


def fmt_bytes_plain(num: object, decimals: int | None = None) -> tuple[str, str]:
    """Return (persian number, unit) for a byte count."""
    try:
        value = max(0.0, float(num or 0))
    except (TypeError, ValueError):
        value = 0.0
    units = ("B", "KB", "MB", "GB", "TB")
    index = 0
    while value >= 1024.0 and index < len(units) - 1:
        value /= 1024.0
        index += 1
    if decimals is None:
        decimals = 0 if index == 0 else (1 if index == 1 else 2)
    return _trim_zeros(f"{value:,.{decimals}f}"), units[index]


def speed_main(bytes_per_sec: object) -> tuple[str, str]:
    """Return the headline (value, unit) for a transfer rate."""
    try:
        value = max(0.0, float(bytes_per_sec or 0))
    except (TypeError, ValueError):
        value = 0.0
    if value >= 1024.0 * 1024.0:
        return fa(_trim_zeros(f"{value / 1048576.0:.2f}")), "MB/s"
    return fa(_trim_zeros(f"{value / 1024.0:.1f}")), "KB/s"


def speed_alt(bytes_per_sec: object) -> str:
    """The same rate expressed in the other unit (KB/s <-> MB/s)."""
    try:
        value = max(0.0, float(bytes_per_sec or 0))
    except (TypeError, ValueError):
        value = 0.0
    if value >= 1024.0 * 1024.0:
        return f"{fa(_trim_zeros(f'{value / 1024.0:,.0f}'))} KB/s"
    return f"{fa(_trim_zeros(f'{value / 1048576.0:.2f}'))} MB/s"


def fmt_seconds(total: object) -> str:
    """Format seconds as an HH:MM:SS Persian clock."""
    try:
        seconds = max(0, int(float(total or 0)))
    except (TypeError, ValueError):
        seconds = 0
    hours, rem = divmod(seconds, 3600)
    minutes, secs = divmod(rem, 60)
    return fa(f"{hours:02d}:{minutes:02d}:{secs:02d}")


def fmt_mb_input(num_bytes: object) -> str:
    """Byte count as an editable MB value (Latin digits)."""
    try:
        value = max(0.0, float(num_bytes or 0)) / 1048576.0
    except (TypeError, ValueError):
        value = 0.0
    return _trim_zeros(f"{value:.2f}")


def gregorian_to_jalali(gy: int, gm: int, gd: int) -> tuple[int, int, int]:
    """Convert a Gregorian date to the Solar Hijri calendar."""
    g_days_in_month = (0, 31, 59, 90, 120, 151, 181, 212, 243, 273, 304, 334)
    gy2 = gy - 1600
    if gy2 >= 0:
        jy = 979
    else:
        jy = 0
        gy2 = gy - 621
    gy3 = gy2 + 1 if gm > 2 else gy2
    days = (
        365 * gy2
        + (gy3 + 3) // 4
        - (gy3 + 99) // 100
        + (gy3 + 399) // 400
        - 80
        + gd
        + g_days_in_month[gm - 1]
    )
    jy += 33 * (days // 12053)
    days %= 12053
    jy += 4 * (days // 1461)
    days %= 1461
    if days > 365:
        jy += (days - 1) // 365
        days = (days - 1) % 365
    if days < 186:
        jm = 1 + days // 31
        jd = 1 + days % 31
    else:
        jm = 7 + (days - 186) // 30
        jd = 1 + (days - 186) % 30
    return jy, jm, jd


def parse_day_key(key: str) -> _dt.date | None:
    """Parse a ``YYYY-MM-DD`` key into a date, or None when invalid."""
    try:
        return _dt.date.fromisoformat(key)
    except (TypeError, ValueError):
        return None


def fa_date(day: _dt.date | str, with_weekday: bool = False) -> str:
    """Human readable Persian date, e.g. ``۱۶ آذر ۱۴۰۵``."""
    if isinstance(day, str):
        parsed = parse_day_key(day)
        if parsed is None:
            return day
        day = parsed
    jy, jm, jd = gregorian_to_jalali(day.year, day.month, day.day)
    text = f"{fa(jd)} {_MONTHS_FA[jm - 1]} {fa(jy)}"
    if with_weekday:
        text = f"{_WEEKDAYS_FA[day.weekday()]}، {text}"
    return text


def fa_date_short(day: _dt.date | str) -> str:
    """Persian date without the year, e.g. ``۱۶ آذر``."""
    if isinstance(day, str):
        parsed = parse_day_key(day)
        if parsed is None:
            return day
        day = parsed
    jy, jm, jd = gregorian_to_jalali(day.year, day.month, day.day)
    return f"{fa(jd)} {_MONTHS_FA[jm - 1]}"


def today_key() -> str:
    return _dt.date.today().isoformat()


def clamp(value: float, low: float, high: float) -> float:
    return low if value < low else high if value > high else value


def safe_int(value: object, default: int = 0) -> int:
    try:
        return int(value)
    except (TypeError, ValueError, OverflowError):
        return default


def nice_rate_limit(value: float) -> float:
    """Round a rate up to a readable axis maximum."""
    value = max(1.0, value)
    for step in (8, 16, 32, 64, 128, 256, 512, 1024, 2048, 4096, 8192, 16384):
        if value <= step * 1024:
            return step * 1024.0
    return float(int(value / (1024.0 * 1024.0)) + 1) * 1024.0 * 1024.0
