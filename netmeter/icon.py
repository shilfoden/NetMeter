"""Programmatically drawn app icon (no external asset needed)."""

from __future__ import annotations

import math
from pathlib import Path

from PIL import Image, ImageDraw


def _mix(color_a: str, color_b: str, t: float) -> tuple[int, int, int]:
    a = tuple(int(color_a[i : i + 2], 16) for i in (1, 3, 5))
    b = tuple(int(color_b[i : i + 2], 16) for i in (1, 3, 5))
    return tuple(round(a[i] + (b[i] - a[i]) * t) for i in range(3))


def build_icon(size: int = 256) -> Image.Image:
    """A dark rounded tile with a green→blue gauge and a white needle."""
    scale = 4
    canvas = size * scale
    image = Image.new("RGBA", (canvas, canvas), (0, 0, 0, 0))
    draw = ImageDraw.Draw(image)

    radius = int(canvas * 0.23)
    draw.rounded_rectangle(
        [0, 0, canvas - 1, canvas - 1],
        radius=radius,
        fill="#0f1622",
        outline="#2a3850",
        width=max(2, int(canvas * 0.014)),
    )

    cx, cy = canvas / 2.0, canvas * 0.57
    radius_arc = canvas * 0.325
    arc_width = max(2, int(canvas * 0.072))
    start, end = 145.0, 395.0
    segments = 72
    for index in range(segments):
        angle0 = start + (end - start) * index / segments
        angle1 = start + (end - start) * (index + 1) / segments + 0.7
        color = _mix("#2dd4a3", "#4d8dff", index / max(1, segments - 1))
        draw.arc(
            [
                cx - radius_arc,
                cy - radius_arc,
                cx + radius_arc,
                cy + radius_arc,
            ],
            angle0,
            angle1,
            fill=color,
            width=arc_width,
        )

    angle = math.radians(318)
    tip_x = cx + math.cos(angle) * radius_arc * 0.80
    tip_y = cy + math.sin(angle) * radius_arc * 0.80
    draw.line(
        [(cx, cy), (tip_x, tip_y)],
        fill="#ffffff",
        width=max(2, int(canvas * 0.026)),
    )
    pivot = canvas * 0.046
    draw.ellipse(
        [cx - pivot, cy - pivot, cx + pivot, cy + pivot],
        fill="#ffffff",
        outline="#0f1622",
        width=max(1, int(canvas * 0.008)),
    )

    # Small highlighted tick at the right end of the gauge.
    tick_angle = math.radians(389)
    tick_x = cx + math.cos(tick_angle) * radius_arc
    tick_y = cy + math.sin(tick_angle) * radius_arc
    tick = canvas * 0.018
    draw.ellipse(
        [tick_x - tick, tick_y - tick, tick_x + tick, tick_y + tick],
        fill="#8fb8ff",
    )

    return image.resize((size, size), Image.LANCZOS)


def ensure_ico(path: Path) -> Path:
    """Create the Windows .ico file on first run (or when missing)."""
    path = Path(path)
    if path.exists() and path.stat().st_size > 0:
        return path
    path.parent.mkdir(parents=True, exist_ok=True)
    image = build_icon(256)
    image.save(
        path,
        format="ICO",
        sizes=[
            (16, 16),
            (20, 20),
            (24, 24),
            (32, 32),
            (40, 40),
            (48, 48),
            (64, 64),
            (128, 128),
            (256, 256),
        ],
    )
    return path
