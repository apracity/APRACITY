"""Native synchronized plots for time histories, phase portraits and motion."""
import math
import tkinter as tk

import numpy as np

from controllab.ui.design_theme import PALETTE as P

FONT = "Microsoft YaHei UI"
INK = P["ink"]
BLUE = P["blue"]
ORANGE = P["orange"]
GREEN = P["green"]
MUTED = P["muted"]


def _bounds(arrays, minimum=0.0):
    low = min(0.0, *(float(np.min(a)) for a in arrays))
    high = max(0.0, *(float(np.max(a)) for a in arrays))
    span = max(high - low, minimum, 1e-6)
    mid = (low + high) / 2
    return mid - 0.56 * span, mid + 0.56 * span


def _num(value):
    return "0" if abs(value) < 1e-12 else f"{value:.3g}"


class Diagram(tk.Canvas):
    """The static lines and moving markers both index the same Run object."""

    def __init__(self, parent, run, title, mode, series, xunit=""):
        super().__init__(
            parent, bg=P["card"], highlightthickness=1, highlightbackground=P["line"], width=210, height=130
        )
        self.run, self.title, self.mode, self.series = run, title, mode, series
        self.xunit = xunit
        self.index = 0
        self.area = None
        self.bind("<Configure>", self.redraw)
        self.set_run(run)

    def set_run(self, run):
        self.run, self.index = run, 0
        if self.mode == "cart":
            self.tracks = [("p", BLUE, "仿真位置")]
            if "ph" in run.data:
                self.tracks.append(("ph", ORANGE, "估计位置"))
            elif "vr" in run.data:
                self.tracks.append(("r", ORANGE, "参考位置"))
            peaks = [float(np.max(np.abs(run.data[key]))) for key, _, _ in self.tracks]
            self.cart_span = 1.12 * max(0.25, *peaks)
        self.redraw()

    def _label(self, x, y, text, anchor="w", color=MUTED, size=9, bold=False):
        self.create_text(
            x, y, text=text, anchor=anchor, fill=color, font=(FONT, size, "bold" if bold else "normal")
        )

    def _x(self, key):
        return self.run.time if key == "time" else self.run.data[key]

    def redraw(self, event=None):
        self.delete("all")
        self.area = None
        w, h = self.winfo_width(), self.winfo_height()
        if min(w, h) < 40:
            return
        self._label(10, 13, self.title, color=INK, size=10, bold=True)
        if self.mode in ("cart", "pendulum"):
            self.show_sample(self.index)
            return
        # Line labels may wrap to a second legend row on narrow windows.
        lx, ly = 10, 32
        for name, color, _, _, dash in self.series:
            item = self.create_text(0, 0, text=name, font=(FONT, 8), anchor="w", fill=color)
            box = self.bbox(item)
            width = box[2] - box[0] + 26
            if lx + width > w - 5 and lx > 10:
                lx, ly = 10, ly + 15
            self.create_line(lx, ly, lx + 12, ly, fill=color, width=2, dash=(4, 2) if dash else ())
            self.coords(item, lx + 16, ly)
            lx += width
        left, right, top, bottom = 53, w - 16, ly + 13, h - 32
        if bottom <= top + 5 or right <= left:
            self.area = None
            return
        self.area = left, right, top, bottom
        self.xrange = (
            (0.0, self.run.time[-1])
            if self.mode == "time"
            else _bounds([self._x(key) for _, _, key, _, _ in self.series])
        )
        self.yrange = _bounds([self.run.data[key] for _, _, _, key, _ in self.series])
        for f in (0.0, 0.5, 1.0):
            y = bottom - f * (bottom - top)
            self.create_line(left, y, right, y, fill=P["grid"])
            self._label(left - 4, y, _num(self.yrange[0] + f * (self.yrange[1] - self.yrange[0])), "e", size=8)
            x = left + f * (right - left)
            self.create_line(x, top, x, bottom, fill=P["grid"])
            self._label(
                x, bottom + 9, _num(self.xrange[0] + f * (self.xrange[1] - self.xrange[0])), "center", size=8
            )
        self._label((left + right) / 2, h - 8, self.xunit, "center", size=8)
        for name, color, xkey, ykey, dash in self.series:
            sx = self._x(xkey)
            sy = self.run.data[ykey]
            xp, yp = self.project(sx, sy)
            points = np.column_stack((xp, yp))
            if ykey in ("u", "request") and self.mode == "time":
                points = np.column_stack((np.repeat(xp, 2)[1:], np.repeat(yp, 2)[:-1]))
            self.create_line(*points.ravel().tolist(), fill=color, width=1 if dash else 1.6,
                             dash=(5, 3) if dash else ())
        self.show_sample(self.index)

    def project(self, x, y):
        left, right, top, bottom = self.area
        xmin, xmax = self.xrange
        ymin, ymax = self.yrange
        return left + (x - xmin) * (right - left) / (xmax - xmin), bottom - (y - ymin) * (bottom - top) / (
            ymax - ymin
        )

    def show_sample(self, index):
        self.index = index
        self.delete("sample")
        if self.mode in ("cart", "pendulum"):
            self.draw_motion(index)
            return
        if self.area is None:
            return
        left, right, top, bottom = self.area
        if self.mode == "time":
            x, _ = self.project(self.run.time[index], 0)
            self.create_line(x, top, x, bottom, fill=MUTED, dash=(2, 3), tags="sample")
        for _, color, xkey, ykey, _ in self.series:
            x, y = self.project(self._x(xkey)[index], self.run.data[ykey][index])
            self.create_oval(x - 3, y - 3, x + 3, y + 3, fill=color, outline="white", tags="sample")

    def draw_motion(self, index):
        w, h = self.winfo_width(), self.winfo_height()
        data = self.run.data
        if min(w, h) < 50:
            return

        def line(*points, **opts):
            return self.create_line(*points, tags="sample", **opts)

        def label(x, y, txt, col, anchor="center"):
            return self.create_text(x, y, text=txt, anchor=anchor, fill=col, font=(FONT, 8), tags="sample")

        if self.mode == "pendulum":
            ox, oy = w / 2, (h + 24) / 2
            length = min((h - 50) * 0.47, w * 0.4)
            line(ox, oy, ox, oy + length, fill=P["line"], dash=(2, 3))
            for key, color, dashed in (("theta", BLUE, False), ("linear", ORANGE, True)):
                angle = data[key][index]
                x, y = ox + length * math.sin(angle), oy + length * math.cos(angle)
                line(ox, oy, x, y, fill=color, width=3 if not dashed else 2, dash=(4, 3) if dashed else ())
                r = 7 if not dashed else 4
                self.create_oval(x - r, y - r, x + r, y + r, fill=color, outline="", tags="sample")
            self.create_oval(ox - 3, oy - 3, ox + 3, oy + 3, fill=INK, tags="sample")
            label(10, 33, "实线 非线性　虚线 线性", MUTED, "w")
            return
        keys = self.tracks
        left, right = 42, w - 30
        # The same zero and metres-to-pixels conversion apply to both tracks for the full run.
        span = self.cart_span
        ox, scale = (left + right) / 2, (right - left) / (2 * span)
        line(ox, 34, ox, h - 21, fill=P["line"], dash=(2, 3))
        for row, (key, color, name) in enumerate(keys):
            y = 42 + (h - 70) * (row + 0.5) / len(keys)
            x = ox + scale * data[key][index]
            line(left - 14, y - 9, left - 14, y + 9, fill=INK, width=3)
            line(left - 13, y + 10, right + 8, y + 10, fill=P["line"], width=2)
            end = x - 9
            points = [left - 12, y]
            for j in range(1, 15):
                points.extend([left - 12 + (end - left + 12) * j / 15, y + (4 if j % 2 else -4)])
            points.extend([end, y])
            line(*points, fill=color)
            self.create_rectangle(x - 9, y - 7, x + 9, y + 7, fill=color, outline="", tags="sample")
            label(10, y - 14, name, color, "w")
        label(left, h - 10, f"−{span:.2g}", MUTED)
        label(ox, h - 10, "0 m", MUTED)
        label(right, h - 10, f"+{span:.2g} m", MUTED)
