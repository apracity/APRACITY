"""Numeric slider controls shared by the simulation and analysis workspaces."""

from dataclasses import dataclass
import math
import tkinter as tk
from tkinter import ttk


@dataclass(frozen=True)
class SliderRange:
    minimum: float
    maximum: float
    step: float | None = None
    bend: float | None = None

    def position(self, value):
        low, high = self.minimum, self.maximum
        if high == low:
            return 0.0
        value = min(high, max(low, value))
        if self.bend is None:
            return (value - low) / (high - low)
        start, end = math.asinh(low / self.bend), math.asinh(high / self.bend)
        return (math.asinh(value / self.bend) - start) / (end - start)

    def value(self, position):
        low, high = self.minimum, self.maximum
        if position <= 0:
            return low
        if position >= 1:
            return high
        if self.bend is None:
            value = low + position * (high - low)
        else:
            start, end = math.asinh(low / self.bend), math.asinh(high / self.bend)
            value = self.bend * math.sinh(start + position * (end - start))
        if self.step:
            value = self.step * round(value / self.step)
        value = float(f"{value:.10g}" if self.step else f"{value:.4g}")
        return min(high, max(low, value))


class ParameterSlider(ttk.Scale):
    """Synchronize a scale with an exact numeric StringVar."""

    def __init__(self, parent, variable, limits, on_change=None, length=84):
        self.text = variable
        self.limits = limits
        self.on_change = on_change
        self.thumb = tk.DoubleVar(master=parent)
        super().__init__(parent, from_=0, to=1, variable=self.thumb,
                         orient="horizontal", command=self._slide, length=length,
                         takefocus=True)
        self._trace = self.text.trace_add("write", self._sync)
        self.bind("<Destroy>", self._destroyed, add="+")
        self._sync()

    def set_limits(self, limits):
        self.limits = limits
        self._sync()

    def _sync(self, *_):
        try:
            value = float(self.text.get())
        except (ValueError, tk.TclError):
            return
        if math.isfinite(value):
            self.thumb.set(self.limits.position(value))

    def _slide(self, position):
        value = f"{self.limits.value(float(position)):.12g}"
        if value != self.text.get():
            self.text.set(value)
            if self.on_change:
                self.on_change()

    def _destroyed(self, event):
        if event.widget is self:
            self.text.trace_remove("write", self._trace)


class NumericInput(ttk.Frame):
    """Pair the slider with an entry for exact values and saved settings."""

    def __init__(self, parent, variable, limits, *, width=8, on_change=None):
        super().__init__(parent)
        self.entry = ttk.Entry(self, textvariable=variable, width=width, justify="right")
        self.entry.pack(fill="x")
        self.slider = ParameterSlider(self, variable, limits, on_change, length=width * 8 + 16)
        self.slider.pack(fill="x")
