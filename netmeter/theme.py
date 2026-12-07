"""Dark theme palette and font discovery."""

from __future__ import annotations

import tkinter.font as tkfont

# Core surfaces
BG = "#0a0e14"
CARD = "#111823"
CARD_ALT = "#0d141d"
BORDER = "#1c2735"
BORDER_SOFT = "#172130"
HOVER = "#18222f"

# Text
TEXT = "#e9eff8"
TEXT_DIM = "#93a1b5"
TEXT_FAINT = "#5e6c81"

# Accents
GREEN = "#2dd4a3"
GREEN_SOFT = "#123a30"
BLUE = "#4d8dff"
BLUE_SOFT = "#14243f"
AMBER = "#f5b544"
AMBER_SOFT = "#3a2c12"
RED = "#ff5d6c"
RED_SOFT = "#3a161f"
PURPLE = "#a08cff"

FONT_CANDIDATES = (
    "Vazirmatn",
    "Vazir",
    "IRANSansX",
    "IRANSans",
    "IRANYekan",
    "Yekan Bakh",
    "Shabnam",
    "Sahel",
    "Estedad",
    "Segoe UI",
    "Tahoma",
)

_FONT_CACHE: str | None = None


def pick_font(root=None) -> str:
    """Return the best available Persian-capable UI font family."""
    global _FONT_CACHE
    if _FONT_CACHE:
        return _FONT_CACHE
    try:
        available = set(tkfont.families(root))
    except Exception:
        available = set()
    for candidate in FONT_CANDIDATES:
        if candidate in available:
            _FONT_CACHE = candidate
            return candidate
    for candidate in FONT_CANDIDATES:
        lowered = candidate.lower()
        for family in available:
            if family.lower() == lowered:
                _FONT_CACHE = family
                return family
    _FONT_CACHE = "Tahoma"
    return _FONT_CACHE


def cap_color(ratio: float) -> str:
    if ratio >= 0.95:
        return RED
    if ratio >= 0.75:
        return AMBER
    return GREEN
