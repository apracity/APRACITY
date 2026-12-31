"""Native, zoomable plots sharing the laboratory's terminal palette."""

from __future__ import annotations

import bisect
import html
from itertools import chain, pairwise
import math
import tkinter as tk
import tkinter.font as tkfont

from controllab.ui.design_theme import MONO, PALETTE, FONT, LINE_WIDTH


class Plot(tk.Canvas):
    def __init__(self, parent, title, unit, x_name="t", x_unit="s", include_zero=True,
                 selection_callback=None, **kwargs):
        options = dict(bg=PALETTE["card"], highlightthickness=1,
                       highlightbackground=PALETTE["line"], highlightcolor=PALETTE["focus"],
                       takefocus=True)
        options.update(kwargs)
        super().__init__(parent, **options)
        self.title, self.unit, self.x_name, self.x_unit = title, unit, x_name, x_unit
        self.include_zero, self.selection_callback = include_zero, selection_callback
        self.series, self.cursor, self.view_range = [], None, None
        self._selection_start = self._pan_origin = None
        self._legend_font = tkfont.Font(self, font=(FONT, 9))
        self._resize_after = None
        self._last_draw_size = None
        self._geometry_cache = None
        self._plot_destroyed = False
        self.bind("<Configure>", self._on_configure)
        self.bind("<Destroy>", self._on_destroy, add="+")
        self.bind("<Motion>", self.hover)
        self.bind("<Leave>", lambda event: self.clear_cursor())
        self.bind("<MouseWheel>", self._wheel)
        self.bind("<Button-4>", self._wheel)
        self.bind("<Button-5>", self._wheel)
        self.bind("<ButtonPress-1>", self._select_start)
        self.bind("<B1-Motion>", self._select_move)
        self.bind("<ButtonRelease-1>", self._select_end)
        self.bind("<ButtonPress-3>", self._pan_start)
        self.bind("<B3-Motion>", self._pan_move)
        self.bind("<ButtonRelease-3>", self._pan_end)
        self.bind("<Double-Button-1>", self.expand)
        self.bind("<Key-r>", lambda event: self.reset_view())
        self.bind("<Key-R>", lambda event: self.reset_view())

        self.bind("<Control-Button-1>", self.expand)
        self.bind("<F11>", self.expand)

    def expand(self, event=None):
        """Independent zoom/pan of a fixed snapshot without changing source limits."""
        window = tk.Toplevel(self)
        window.title(self.title + "  /  快照")
        window.geometry(f"{min(1280,self.winfo_screenwidth()-40)}x{min(760,self.winfo_screenheight()-96)}")
        plot = Plot(window, self.title, self.unit, self.x_name, self.x_unit, self.include_zero)
        plot.pack(fill="both", expand=True)
        plot.set_data(self.series)
        window.bind("<Escape>", lambda e: window.destroy())
        plot.focus_set()
        return "break"

    def _on_configure(self, event):
        if (not self._plot_destroyed and
                (event.width, event.height) != self._last_draw_size and
                self._resize_after is None):
            self._resize_after = self.after_idle(self._redraw_resized)

    def _redraw_resized(self):
        self._resize_after = None
        # Geometry may change several times before idle, or return to its old
        # size. Draw the final allocation rather than an earlier event's size.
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
        cleaned = []
        for name, color, xs, ys, dashed in series:
            if len(xs) != len(ys):
                raise ValueError("绘图的横纵坐标长度必须相同。")
            xs, ys = list(map(float, xs)), list(map(float, ys))
            if any(not math.isfinite(value) for value in chain(xs, ys)):
                raise ValueError("绘图数据必须是有限数值，请先清理空值或异常值。")
            if any(right < left for left, right in pairwise(xs)):
                raise ValueError("绘图横坐标应按递增顺序排列。")
            cleaned.append((str(name), color, xs, ys, bool(dashed)))
        self.series = cleaned
        self._geometry_cache = None
        if self.view_range is not None:
            self.view_range = self._clamp_range(*self.view_range)
        if self.winfo_width() > 1:
            self.redraw()
        else:
            self._last_draw_size = None

    def _data_extent(self):
        nonempty = [xs for _, _, xs, _, _ in self.series if xs]
        if not nonempty:
            return 0.0, 1.0
        xmin, xmax = min(xs[0] for xs in nonempty), max(xs[-1] for xs in nonempty)
        if xmin == xmax:
            padding = max(abs(xmin) * 0.01, 0.5)
            return xmin - padding, xmax + padding
        return xmin, xmax

    def visible_x_range(self):
        return self.view_range if self.view_range is not None else self._data_extent()

    def _clamp_range(self, xmin, xmax):
        data_min, data_max = self._data_extent()
        full = data_max - data_min
        minimum = max(full * 1e-6, math.ulp(max(abs(data_min), abs(data_max), 1.0)) * 16)
        span = min(full, max(minimum, xmax - xmin))
        xmin = min(max(xmin, data_min), data_max - span)
        return float(xmin), float(xmin + span)

    def set_view_range(self, xmin, xmax):
        xmin, xmax = float(xmin), float(xmax)
        if not math.isfinite(xmin) or not math.isfinite(xmax) or xmax <= xmin:
            raise ValueError("可视范围应为有限数值，且右边界大于左边界。")
        self.view_range = self._clamp_range(xmin, xmax)
        self.redraw()

    def reset_view(self):
        self.view_range = None
        self._selection_start = self._pan_origin = None
        self.redraw()
        return "break"

    def _legend_layout(self, left, right):
        entries, x, row = [], left, 0
        for name, color, _, _, dashed in self.series:
            label = name
            max_width = max(40, right - left - 40)
            while len(label) > 2 and self._legend_font.measure(label) > max_width:
                label = label[:-2] + "…"
            width = self._legend_font.measure(label) + 42
            if x > left and x + width > right:
                x, row = left, row + 1
            entries.append((x, row, label, color, dashed))
            x += width
        return entries, row + 1 if entries else 1

    def geometry_data(self):
        # Preserve the original seven-element API; xmin is available separately
        # through visible_x_range(). Axes always label the actual sample values.
        actual_w, actual_h = self.winfo_width(), self.winfo_height()
        w = actual_w if actual_w > 1 else max(int(float(self.cget("width"))), 320)
        h = actual_h if actual_h > 1 else max(int(float(self.cget("height"))), 180)
        key = (w, h, self.view_range, self.include_zero)
        if self._geometry_cache is not None and self._geometry_cache[0] == key:
            return self._geometry_cache[1]
        right, bottom = w - 24, h - (37 if h < 160 else 48)
        xmin, xmax = self.visible_x_range()
        values = []
        for _, _, xs, ys, _ in self.series:
            start, end = bisect.bisect_left(xs, xmin), bisect.bisect_right(xs, xmax)
            values.extend(ys[start:end])
        if not values:
            values = [0.0]
        if self.include_zero:
            values.append(0.0)
        lo, hi = min(values), max(values)
        span = hi - lo
        if not math.isfinite(span):
            raise ValueError("数据幅值跨度超出绘图范围，请先缩放单位。")
        # Do not magnify a few floating-point rounding steps into a waveform.
        # The tolerance follows local float spacing, not an absolute sensor unit.
        numerically_flat = span <= 1024 * math.ulp(max(abs(lo), abs(hi)))
        padding = max(abs(lo) * 0.002, 1e-12) if numerically_flat else span * 0.12
        lo, hi = lo - padding, hi + padding
        label_width = max(self._legend_font.measure(self._axis_text(value, hi - lo)) for value in (lo, hi))
        left = max(66, min(160, label_width + 16))
        _, rows = self._legend_layout(left, right)
        top = min(bottom - 15, (48 if h < 160 else 58) + 16 * (rows - 1))
        geometry = left, top, right, bottom, lo, hi, xmax
        self._geometry_cache = key, geometry
        return geometry

    @staticmethod
    def _axis_text(value, span):
        step = abs(span) / 5
        decimals = max(0, min(12, math.ceil(-math.log10(step)) + 1)) if step else 3
        if abs(value) >= 1e12 or (abs(value) > 0 and abs(value) < 1e-8):
            return f"{value:.7e}"
        return f"{value:.{decimals}f}"

    @staticmethod
    def sampled(xs, ys):
        count = min(len(xs), len(ys))
        if count <= 1300:
            return list(zip(xs[:count], ys[:count]))
        stride = max(1, math.ceil(count / 650))
        indexes = {0, count - 1}
        for start in range(0, count, stride):
            end = min(count, start + stride)
            indexes.add(min(range(start, end), key=ys.__getitem__))
            indexes.add(max(range(start, end), key=ys.__getitem__))
        return [(xs[i], ys[i]) for i in sorted(indexes)]

    @staticmethod
    def nearest_sample(xs, ys, x):
        """Return a measured point, or None outside this series' own extent."""
        if len(xs) == 0 or len(ys) == 0 or x < xs[0] or x > xs[-1]:
            return None
        index = bisect.bisect_left(xs, x)
        if index and (index == len(xs) or x - xs[index - 1] <= xs[index] - x):
            index -= 1
        return float(xs[index]), float(ys[index])

    def hover_values(self, x):
        return [(name, self.nearest_sample(xs, ys, x)) for name, _, xs, ys, _ in self.series]

    def _visible_points(self, xs, ys):
        xmin, xmax = self.visible_x_range()
        start = max(0, bisect.bisect_left(xs, xmin) - 1)
        end = min(len(xs), bisect.bisect_right(xs, xmax) + 1)
        return self.sampled(xs[start:end], ys[start:end])

    @staticmethod
    def _clip_line(x0, y0, x1, y1, left, top, right, bottom):
        """Liang-Barsky clipping keeps native canvas lines inside the axes."""
        dx, dy, low, high = x1 - x0, y1 - y0, 0.0, 1.0
        for p, q in ((-dx, x0 - left), (dx, right - x0), (-dy, y0 - top), (dy, bottom - y0)):
            if p == 0:
                if q < 0:
                    return None
                continue
            ratio = q / p
            if p < 0:
                low = max(low, ratio)
            else:
                high = min(high, ratio)
            if low > high:
                return None
        return x0 + low * dx, y0 + low * dy, x0 + high * dx, y0 + high * dy

    def _pixel_points(self, xs, ys, geometry):
        left, top, right, bottom, lo, hi, xmax = geometry
        xmin, _ = self.visible_x_range()
        return [(left + (right - left) * (x - xmin) / (xmax - xmin),
                 bottom - (bottom - top) * (y - lo) / (hi - lo))
                for x, y in self._visible_points(xs, ys)]

    def redraw(self):
        if self._plot_destroyed:
            return
        self._cancel_resize_redraw()
        self.delete("all")
        geometry = self.geometry_data()
        left, top, right, bottom, lo, hi, xmax = geometry
        xmin, _ = self.visible_x_range()
        compact = self.winfo_height() > 1 and self.winfo_height() < 160
        title_y = 16 if compact else 21
        self.create_rectangle(13, title_y-7, 18, title_y+7, fill=PALETTE["accent"], outline=PALETTE["ink"])
        self.create_text(27, title_y, text=self.title, anchor="w", font=(FONT, 10 if compact else 11, "bold"), fill=PALETTE["ink"])
        self.create_text(right, title_y, text=self.unit, anchor="e", font=(FONT, 8 if compact else 9), fill=PALETTE["muted"])
        if not any(xs for _, _, xs, _, _ in self.series):
            self.create_text((left+right)/2, (top+bottom)/2, text="等待数据",
                             fill=PALETTE["muted"], font=(FONT, 9))
            self._last_draw_size = self.winfo_width(), self.winfo_height()
            return
        divisions = 1 if bottom - top < 35 else 2 if bottom - top < 100 else 4
        for i in range(divisions + 1):
            py, value = top + (bottom - top) * i / divisions, hi - (hi - lo) * i / divisions
            self.create_line(left, py, right, py, fill=PALETTE["grid"])
            self.create_text(left - 9, py, text=self._axis_text(value, hi - lo), anchor="e", font=(MONO, 9), fill=PALETTE["muted"])
        tick_width = max(self._legend_font.measure(self._axis_text(v, xmax-xmin)) for v in (xmin,xmax))
        count = min(5, max(1, (right-left)//(tick_width+24)))
        for i in range(count+1):
            px, value = left + (right - left) * i / count, xmin + (xmax - xmin) * i / count
            self.create_line(px, top, px, bottom, fill=PALETTE["grid_minor"])
            self.create_text(px, bottom + 14, anchor="e" if i == count and tick_width > 40 else "center", text=self._axis_text(value, xmax - xmin), font=(MONO, 9), fill=PALETTE["muted"])
        for x, y, dx, dy in ((left, top, 1, 1), (right, top, -1, 1), (left, bottom, 1, -1), (right, bottom, -1, -1)):
            self.create_line(x + dx * 7, y, x, y, x, y + dy * 7, fill=PALETTE["focus"])
        if lo <= 0 <= hi:
            zero = bottom - (bottom - top) * (0 - lo) / (hi - lo)
            self.create_line(left, zero, right, zero, fill=PALETTE["line"], dash=(2, 4))
        entries, _ = self._legend_layout(left, right)
        for x, row, name, color, dashed in entries:
            y = (34 if compact else 42) + 16 * row
            self.create_line(x, y, x + 18, y, fill=color, width=2, dash=(4, 3) if dashed else ())
            self.create_text(x + 24, y, text=name, anchor="w", font=(FONT, 9), fill=PALETTE["muted"])
        for _, color, xs, ys, dashed in self.series:
            points = self._pixel_points(xs, ys, geometry)
            paths, path = [], []
            for (x0, y0), (x1, y1) in zip(points, points[1:]):
                clipped = self._clip_line(x0, y0, x1, y1, left, top, right, bottom)
                if clipped is not None:
                    if path and math.isclose(path[-2], clipped[0], abs_tol=1e-7) and math.isclose(path[-1], clipped[1], abs_tol=1e-7):
                        path.extend(clipped[2:])
                    else:
                        if path:
                            paths.append(path)
                        path = list(clipped)
                elif path:
                    paths.append(path)
                    path = []
            if path:
                paths.append(path)
            # Windows Tk uses a costly drawing path for wide dashed polylines.
            for path in paths:
                self.create_line(*path, fill=color, width=1 if dashed else LINE_WIDTH,
                                 dash=(5, 4) if dashed else (), tags="series")
            if len(points) == 1:
                x, y = points[0]
                if left <= x <= right and top <= y <= bottom:
                    self.create_oval(x - 2, y - 2, x + 2, y + 2, fill=color, outline=color, tags="series")
        footer_y = bottom + (28 if compact else 35)
        self.create_text(left, footer_y, text=f"{self.x_name} / {self.x_unit}", anchor="w", font=(MONO, 8), fill=PALETTE["muted"])
        if not compact:
            self.create_text(right, footer_y, text="滚轮缩放 · 右键平移 · R 复位 · 双击放大", anchor="e", font=(FONT, 8), fill=PALETTE["muted"])
        self._last_draw_size = self.winfo_width(), self.winfo_height()

    def _inside(self, event):
        left, top, right, bottom, *_ = self.geometry_data()
        return left <= event.x <= right and top <= event.y <= bottom

    def _x_value(self, pixel):
        left, _, right, *_ = self.geometry_data()
        xmin, xmax = self.visible_x_range()
        return xmin + min(1.0, max(0.0, (pixel - left) / (right - left))) * (xmax - xmin)

    peer = None

    def clear_cursor(self):
        self.delete("cursor")
        if self.peer is not None:
            self.peer.delete("cursor")

    def hover(self, event):
        self.clear_cursor()
        if not self.series or self._selection_start is not None or self._pan_origin is not None or not self._inside(event):
            return
        x = self._x_value(event.x)
        self.show_cursor(x, event.x)
        if self.peer is not None and self.peer.series:
            a,b = self.peer.visible_x_range()
            if a <= x <= b and b > a:
                l,_,r,*_ = self.peer.geometry_data()
                self.peer.show_cursor(x, l+(r-l)*(x-a)/(b-a))

    def show_cursor(self, x, pixel):
        left, top, right, bottom, *_ = self.geometry_data()
        self.cursor = x
        labels = [f"{self.x_name}={x:.5g} {self.x_unit}"]
        for name, sample in self.hover_values(x):
            labels.append(f"{name} —" if sample is None else f"{name} {sample[1]:.5g} @{sample[0]:.5g}")
        self.create_line(pixel, top, pixel, bottom, fill=PALETTE["focus"], dash=(3, 3), tags="cursor")
        # Wrap the entire sample readout on the side opposite the pointer.
        anchor = "ne" if pixel < (left+right)/2 else "nw"
        tx = right-7 if anchor == "ne" else left+7
        item = self.create_text(tx, top+4, text="   ".join(labels), anchor=anchor,
                                width=max(100,right-left-20), fill=PALETTE["ink"],
                                font=(FONT, 9), tags="cursor")
        x1,y1,x2,y2 = self.bbox(item)
        box = self.create_rectangle(x1-4,y1-2,x2+4,y2+2,fill=PALETTE["field"],
                                    outline=PALETTE["line"],tags="cursor")
        self.tag_lower(box,item)

    def _wheel(self, event):
        if not self.series or not self._inside(event):
            return None
        self.focus_set()
        number, delta = getattr(event, "num", None), getattr(event, "delta", 0)
        steps = 1 if number == 4 else -1 if number == 5 else delta / 120
        steps = min(8, max(-8, steps))
        if not steps:
            return "break"
        xmin, xmax = self.visible_x_range()
        anchor, factor = self._x_value(event.x), 0.8 ** steps
        self.set_view_range(anchor - (anchor - xmin) * factor, anchor + (xmax - anchor) * factor)
        return "break"

    def _select_start(self, event):
        if self.series and self._inside(event):
            self.focus_set()
            self._selection_start = event.x
            self.clear_cursor()

    def _select_move(self, event):
        self.delete("selection")
        if self._selection_start is not None:
            left, top, right, bottom, *_ = self.geometry_data()
            end = min(right, max(left, event.x))
            self.create_rectangle(self._selection_start, top, end, bottom, outline=PALETTE["focus"], dash=(4, 3), tags="selection")

    def _select_end(self, event):
        self.delete("selection")
        start, self._selection_start = self._selection_start, None
        if start is not None and abs(event.x - start) >= 6:
            xmin, xmax = sorted((self._x_value(start), self._x_value(event.x)))
            if xmax > xmin:
                self.set_view_range(xmin, xmax)
                if self.selection_callback is not None:
                    self.selection_callback(self.visible_x_range())

    def _pan_start(self, event):
        if self.series and self._inside(event):
            self.focus_set()
            self._pan_origin = (event.x, self.visible_x_range())
            self.delete("cursor")

    def _pan_move(self, event):
        if self._pan_origin is None:
            return
        left, _, right, *_ = self.geometry_data()
        pixel, (xmin, xmax) = self._pan_origin
        shift = (event.x - pixel) / (right - left) * (xmax - xmin)
        self.set_view_range(xmin - shift, xmax - shift)

    def _pan_end(self, event):
        self._pan_origin = None

    def svg(self):
        geometry = self.geometry_data()
        left, top, right, bottom, lo, hi, xmax = geometry
        xmin, _ = self.visible_x_range()
        width, height = right + 24, bottom + 48
        parts = [f'<svg xmlns="http://www.w3.org/2000/svg" width="{width}" height="{height}" viewBox="0 0 {width} {height}">',
                 f'<rect width="100%" height="100%" fill="{PALETTE["card"]}"/>',
                 f'<defs><clipPath id="plot-area"><rect x="{left}" y="{top}" width="{right-left}" height="{bottom-top}"/></clipPath></defs>',
                 f'<text x="20" y="24" fill="{PALETTE["ink"]}" font-family="sans-serif" font-size="16">{html.escape(self.title)}</text>']
        for i in range(5):
            py, value = top + (bottom - top) * i / 4, hi - (hi - lo) * i / 4
            parts.extend((f'<path d="M {left} {py} H {right}" stroke="{PALETTE["grid"]}"/>',
                          f'<text x="{left-8}" y="{py+4}" text-anchor="end" fill="{PALETTE["muted"]}" font-size="12">{self._axis_text(value, hi-lo)}</text>'))
        tick_width = max(self._legend_font.measure(self._axis_text(v, xmax-xmin)) for v in (xmin,xmax))
        count = min(5, max(1, (right-left)//(tick_width+24)))
        for i in range(count+1):
            px, value = left + (right - left) * i / count, xmin + (xmax - xmin) * i / count
            parts.append(f'<text x="{px}" y="{bottom+20}" text-anchor="middle" fill="{PALETTE["muted"]}" font-size="12">{self._axis_text(value, xmax-xmin)}</text>')
        entries, _ = self._legend_layout(left, right)
        for x, row, name, color, _ in entries:
            parts.append(f'<text x="{x}" y="{46+16*row}" fill="{html.escape(color, quote=True)}" font-size="12">{html.escape(name)}</text>')
        for _, color, xs, ys, dashed in self.series:
            points = " ".join(f"{x:.3f},{y:.3f}" for x, y in self._pixel_points(xs, ys, geometry))
            dash = ' stroke-dasharray="5 4"' if dashed else ""
            parts.append(f'<polyline points="{points}" clip-path="url(#plot-area)" fill="none" stroke="{html.escape(color, quote=True)}" stroke-width="2"{dash}/>')
        parts.append(f'<text x="{right}" y="22" text-anchor="end" fill="{PALETTE["muted"]}" font-size="12">{html.escape(self.unit)}</text>')
        parts.append(f'<text x="{left}" y="{bottom+38}" fill="{PALETTE["muted"]}" font-size="12">{html.escape(self.x_name)} / {html.escape(self.x_unit)}</text></svg>')
        return "\n".join(parts)
