"""Small native frequency/pole figures with honest logarithmic frequency axes."""
from __future__ import annotations

import html
import math
import tkinter as tk

from controllab.ui.design_theme import PALETTE


class FrequencyPlot(tk.Canvas):
    """Canvas plot. Frequency inputs stay in Hz; only the display is logarithmic."""

    def __init__(self, parent, title, unit, *, poles=False, colors=None, **kwargs):
        self.colors = colors or PALETTE
        options = dict(bg=self.colors["card"], highlightthickness=1,
                       highlightbackground=self.colors["line"], width=720, height=260)
        options.update(kwargs)
        super().__init__(parent, **options)
        self.title, self.unit, self.poles = title, unit, poles
        self.series = []
        self._resize_after = None
        self._last_draw_size = None
        self._plot_destroyed = False
        self.bind("<Configure>", self._on_configure)
        self.bind("<Destroy>", self._on_destroy, add="+")
        self.bind("<Motion>", self.hover)
        self.bind("<Leave>", lambda event: self.delete("cursor"))

    def _on_configure(self, event):
        if (not self._plot_destroyed and
                (event.width, event.height) != self._last_draw_size and
                self._resize_after is None):
            self._resize_after = self.after_idle(self._redraw_resized)

    def _redraw_resized(self):
        self._resize_after = None
        if (not self._plot_destroyed and
                (self.winfo_width(), self.winfo_height()) != self._last_draw_size):
            self.redraw()

    def _cancel_resize_redraw(self):
        if self._resize_after is not None:
            pending, self._resize_after = self._resize_after, None
            self.after_cancel(pending)

    def _on_destroy(self, event):
        if event.widget is self:
            self._plot_destroyed = True
            self._cancel_resize_redraw()

    def set_data(self, series):
        clean = []
        for name, color, xs, ys, dashed in series:
            xs, ys = list(map(float, xs)), list(map(float, ys))
            if len(xs) != len(ys) or any(not math.isfinite(x) for x in xs+ys):
                raise ValueError("频域图坐标必须等长并且是有限数值。")
            if not self.poles and (any(x <= 0 for x in xs) or any(b < a for a, b in zip(xs, xs[1:]))):
                raise ValueError("频率必须大于零并按递增顺序排列。")
            clean.append((str(name), str(color), xs, ys, bool(dashed)))
        self.series = clean
        self.redraw()

    def _size(self):
        width, height = self.winfo_width(), self.winfo_height()
        return (max(260, width if width > 1 else int(float(self.cget("width"))))), (max(170, height if height > 1 else int(float(self.cget("height")))))

    def geometry_data(self):
        w, h = self._size()
        left, right, top, bottom = 76., w-28., 55., h-41.
        if self.poles:
            radius = max([1.15]+[math.hypot(x, y)*1.15 for _, _, xs, ys, _ in self.series for x, y in zip(xs, ys)])
            # Equal scales make the z-plane unit circle a circle on screen.
            side = min(right-left, bottom-top)
            cx, cy = (left+right)/2, (top+bottom)/2
            return cx-side/2, cy-side/2, cx+side/2, cy+side/2, -radius, radius, -radius, radius
        xs = [x for _, _, xx, _, _ in self.series for x in xx]
        ys = [y for _, _, _, yy, _ in self.series for y in yy]
        xmin, xmax = (math.log10(min(xs)), math.log10(max(xs))) if xs else (-2., 2.)
        if xmax <= xmin:
            xmin, xmax = xmin-.5, xmax+.5
        lo, hi = (min(ys+[0.]), max(ys+[0.])) if ys else (-1., 1.)
        padding = max((hi-lo)*.12, .1)
        return left, top, right, bottom, xmin, xmax, lo-padding, hi+padding

    def _elements(self):
        """Shared vector primitives keep saved SVG identical to the native plot."""
        p, g = self.colors, self.geometry_data()
        left, top, right, bottom, xmin, xmax, lo, hi = g
        elements = []
        def line(x1, y1, x2, y2, color, width=1, dash=False):
            elements.append(("line", (x1, y1, x2, y2), color, width, dash))
        def text(x, y, content, color=None, anchor="middle", size=10):
            elements.append(("text", (x, y), color or p["muted"], str(content), anchor, size))
        def pixel(x, y):
            return left+(right-left)*(x-xmin)/(xmax-xmin), bottom-(bottom-top)*(y-lo)/(hi-lo)
        text(14, 18, self.title, p["ink"], "start", 12)
        xlegend = left
        for name, color, _, _, dashed in self.series:
            line(xlegend, 36, xlegend+20, 36, color, 2, dashed)
            text(xlegend+25, 36, name, p["ink"], "start", 9)
            xlegend += max(105, len(name)*11+36)
        for j in range(6):
            y = lo+(hi-lo)*j/5
            _, yp = pixel(xmin, y)
            line(left, yp, right, yp, p["grid"])
            text(left-8, yp, f"{y:.3g}", anchor="end", size=9)
        if self.poles:
            for j in range(5):
                x = xmin+(xmax-xmin)*j/4
                xp, _ = pixel(x, 0)
                line(xp, top, xp, bottom, p["grid"])
                text(xp, bottom+17, f"{x:.3g}", size=9)
            circle = [pixel(math.cos(i*math.pi/90), math.sin(i*math.pi/90)) for i in range(181)]
            elements.append(("polyline", circle, p["muted"], 1, True))
            xzero, yzero = pixel(0, 0)
            line(xzero, top, xzero, bottom, p["line"])
            line(left, yzero, right, yzero, p["line"])
            text((left+right)/2, bottom+32, "Re(z) · 单位圆 |z| = 1", size=9)
            text(left, top-9, "Im(z)", anchor="start", size=9)
        else:
            count = xmax-xmin
            decades = list(range(math.ceil(xmin), math.floor(xmax)+1))
            ticks = [(float(i), f"{10.**i:.3g}") for i in decades]
            if len(ticks) < 2:
                ticks = [(xmin+(xmax-xmin)*j/4, f"{10.**(xmin+(xmax-xmin)*j/4):.3g}") for j in range(5)]
            for x, label in ticks:
                xp, _ = pixel(x, 0)
                line(xp, top, xp, bottom, p["grid"])
                text(xp, bottom+17, label, size=9)
            if count <= 6:
                for decade in range(math.floor(xmin), math.ceil(xmax)):
                    for multiple in (2, 5):
                        x = decade+math.log10(multiple)
                        if xmin < x < xmax:
                            xp, _ = pixel(x, 0)
                            line(xp, top, xp, bottom, p["grid_minor"])
            text((left+right)/2, bottom+32, "频率 f / Hz · 对数刻度", size=9)
            text(left, top-9, self.unit, anchor="start", size=9)
        line(left, top, left, bottom, p["line"])
        line(left, bottom, right, bottom, p["line"])
        for _, color, xs, ys, dashed in self.series:
            pts = [pixel(x if self.poles else math.log10(x), y) for x, y in zip(xs, ys)]
            if self.poles:
                for x, y in pts:
                    if dashed:
                        elements.append(("oval", (x-4, y-4, x+4, y+4), color, 2, False))
                    else:
                        line(x-4, y-4, x+4, y+4, color, 2)
                        line(x-4, y+4, x+4, y-4, color, 2)
            elif len(pts) > 1:
                elements.append(("polyline", pts, color, 2, dashed))
            elif pts:
                x, y = pts[0]
                elements.append(("oval", (x-4, y-4, x+4, y+4), color, 2, False))
        if not any(xs for _, _, xs, _, _ in self.series):
            text((left+right)/2, (top+bottom)/2, "此方法无此项曲线；请查看说明与适用条件。", size=10)
        return elements

    def redraw(self):
        if self._plot_destroyed:
            return
        self._cancel_resize_redraw()
        self.delete("all")
        for kind, coords, color, a, b, *extra in self._elements():
            if kind == "text":
                anchor = {"middle": "center", "start": "w", "end": "e"}[b]
                self.create_text(*coords, text=a, fill=color, anchor=anchor, font=("Microsoft YaHei UI", extra[0]))
            elif kind in ("line", "polyline"):
                flat = [value for point in coords for value in point] if kind == "polyline" else coords
                self.create_line(*flat, fill=color, width=1 if b else a, dash=(4, 3) if b else ())
            elif kind == "oval":
                self.create_oval(*coords, outline=color, width=a)
        self._last_draw_size = self.winfo_width(), self.winfo_height()

    def hover(self, event):
        self.delete("cursor")
        left, top, right, bottom, xmin, xmax, lo, hi = self.geometry_data()
        if not (left <= event.x <= right and top <= event.y <= bottom):
            return
        x = xmin+(xmax-xmin)*(event.x-left)/(right-left)
        y = hi-(hi-lo)*(event.y-top)/(bottom-top)
        label = f"Re(z) {x:.5g} / Im(z) {y:.5g}" if self.poles else f"f {10.**x:.5g} Hz / {y:.5g} {self.unit}"
        self.create_line(event.x, top, event.x, bottom, fill=self.colors["muted"], dash=(3, 3), tags="cursor")
        self.create_text(right-4, top+10, text=label, fill=self.colors["ink"], anchor="e", tags="cursor", font=("Consolas", 10))

    def to_svg(self):
        w, h = self._size()
        rows = [f'<svg xmlns="http://www.w3.org/2000/svg" width="{w}" height="{h}" viewBox="0 0 {w} {h}">',
                f'<rect width="100%" height="100%" fill="{self.colors["card"]}"/>']
        for kind, coords, color, a, b, *extra in self._elements():
            dash = ' stroke-dasharray="4 3"' if b and kind != "text" else ""
            if kind == "text":
                rows.append(f'<text x="{coords[0]:.5g}" y="{coords[1]:.5g}" fill="{color}" text-anchor="{b}" dominant-baseline="middle" font-family="Microsoft YaHei UI,sans-serif" font-size="{extra[0]}">{html.escape(a)}</text>')
            elif kind == "line":
                x1, y1, x2, y2 = coords
                rows.append(f'<line x1="{x1:.5g}" y1="{y1:.5g}" x2="{x2:.5g}" y2="{y2:.5g}" stroke="{color}" stroke-width="{a}"{dash}/>')
            elif kind == "polyline":
                points = " ".join(f"{x:.5g},{y:.5g}" for x, y in coords)
                rows.append(f'<polyline points="{points}" fill="none" stroke="{color}" stroke-width="{a}"{dash}/>')
            elif kind == "oval":
                x1, y1, x2, y2 = coords
                rows.append(f'<ellipse cx="{(x1+x2)/2:.5g}" cy="{(y1+y2)/2:.5g}" rx="{(x2-x1)/2:.5g}" ry="{(y2-y1)/2:.5g}" fill="none" stroke="{color}" stroke-width="{a}"/>')
        return "\n".join(rows+["</svg>"])
