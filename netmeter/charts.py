"""Live speed chart embedded in the Tk UI (matplotlib, no pyplot)."""

from __future__ import annotations

import logging

import matplotlib

matplotlib.use("TkAgg")

from matplotlib.backends.backend_tkagg import FigureCanvasTkAgg
from matplotlib.figure import Figure
from matplotlib.ticker import FuncFormatter

from . import theme, utils

log = logging.getLogger(__name__)
logging.getLogger("matplotlib").setLevel(logging.WARNING)

matplotlib.rcParams["font.family"] = ["Vazir", "Segoe UI", "DejaVu Sans"]
matplotlib.rcParams["axes.unicode_minus"] = False


class SpeedChart:
    """Two-line rolling chart with an area fill, optimised for 1 Hz updates."""

    def __init__(self, master) -> None:
        self._unit = "KB/s"
        self._top = 64 * 1024.0
        self._points = 60
        self._last_down: list[float] = []
        self._last_up: list[float] = []

        self.fig = Figure(figsize=(4.4, 1.7), dpi=100, facecolor=theme.CARD)
        self.ax = self.fig.add_axes([0.105, 0.14, 0.885, 0.78])
        self._style_axes()

        self.canvas = FigureCanvasTkAgg(self.fig, master=master)
        self.widget = self.canvas.get_tk_widget()
        self.widget.configure(
            background=theme.CARD,
            highlightthickness=0,
            borderwidth=0,
            takefocus=0,
        )

        (self._line_down,) = self.ax.plot(
            [], [], color=theme.GREEN, linewidth=1.7, solid_capstyle="round", zorder=4
        )
        (self._line_up,) = self.ax.plot(
            [], [], color=theme.BLUE, linewidth=1.5, solid_capstyle="round", zorder=3
        )
        self._fill_down = None
        self._fill_up = None
        self._unit_text = self.ax.text(
            0.0,
            1.02,
            "KB/s",
            transform=self.ax.transAxes,
            color=theme.TEXT_FAINT,
            fontsize=8,
            ha="left",
            va="bottom",
        )
        self._reset_view()
        self.canvas.draw()

    # ------------------------------------------------------------------ setup
    def _style_axes(self) -> None:
        self.ax.set_facecolor(theme.CARD)
        for spine in self.ax.spines.values():
            spine.set_visible(False)
        self.ax.grid(axis="y", color=theme.BORDER_SOFT, linewidth=0.8)
        self.ax.set_axisbelow(True)
        self.ax.tick_params(axis="y", colors=theme.TEXT_FAINT, labelsize=8, length=0, pad=5)
        self.ax.tick_params(axis="x", bottom=False, labelbottom=False)
        self.ax.set_xlim(-59, 0)
        self.ax.set_ylim(0, 64)
        self.ax.locator_params(axis="y", nbins=4)
        self.ax.yaxis.set_major_formatter(FuncFormatter(self._tick_label))

    def _tick_label(self, value: float, _pos: int) -> str:
        if self._unit == "MB/s":
            text = f"{value:.2f}".rstrip("0").rstrip(".")
        else:
            text = f"{value:.0f}"
        return utils.fa(text)

    def _reset_view(self) -> None:
        self._top = 64 * 1024.0
        self._unit = "KB/s"
        self._unit_text.set_text(self._unit)
        self._line_down.set_data([], [])
        self._line_up.set_data([], [])
        self.ax.set_ylim(0, self._top / 1024.0)

    # ----------------------------------------------------------------- update
    def update(self, down_values: list[float], up_values: list[float]) -> None:
        self._last_down = list(down_values)
        self._last_up = list(up_values)
        count = max(len(self._last_down), len(self._last_up), 2)
        xs = list(range(-count + 1, 1))
        down = [0.0] * (count - len(self._last_down)) + self._last_down
        up = [0.0] * (count - len(self._last_up)) + self._last_up

        peak = max(max(down, default=0.0), max(up, default=0.0), 8 * 1024.0)
        target = utils.nice_rate_limit(peak * 1.15)
        if target > self._top or target < self._top * 0.5:
            self._top = target

        unit = "MB/s" if self._top >= 1024 * 1024 else "KB/s"
        factor = 1048576.0 if unit == "MB/s" else 1024.0
        if unit != self._unit:
            self._unit = unit
            self._unit_text.set_text(unit)

        self.ax.set_xlim(-count + 1, 0)
        self.ax.set_ylim(0, self._top / factor)

        y_down = [max(0.0, value) / factor for value in down]
        y_up = [max(0.0, value) / factor for value in up]
        self._line_down.set_data(xs, y_down)
        self._line_up.set_data(xs, y_up)

        if self._fill_down is not None:
            self._fill_down.remove()
        if self._fill_up is not None:
            self._fill_up.remove()
        self._fill_down = self.ax.fill_between(
            xs, y_down, 0, color=theme.GREEN, alpha=0.12, linewidth=0, zorder=2
        )
        self._fill_up = self.ax.fill_between(
            xs, y_up, 0, color=theme.BLUE, alpha=0.10, linewidth=0, zorder=1
        )
        self.ax.yaxis.set_major_formatter(FuncFormatter(self._tick_label))
        self.canvas.draw_idle()

    def clear(self) -> None:
        self._reset_view()
        self.canvas.draw_idle()

    def refresh_theme(self) -> None:
        """Repaint static elements after a theme/scale change."""
        self.fig.set_facecolor(theme.CARD)
        self.ax.set_facecolor(theme.CARD)
        self.ax.grid(axis="y", color=theme.BORDER_SOFT, linewidth=0.8)
        self._unit_text.set_color(theme.TEXT_FAINT)
        self.ax.tick_params(axis="y", colors=theme.TEXT_FAINT)
        self.canvas.draw_idle()
