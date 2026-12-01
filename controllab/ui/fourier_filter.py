"""A sampled, causal filter experiment with synchronized time and frequency views."""
from __future__ import annotations

import copy
import math
import tkinter as tk
from tkinter import ttk

from controllab.ui.parameter_slider import NumericInput, SliderRange

import numpy as np

from controllab.core.filter_lab import filter_experiment, response_at
from controllab.ui.plot_widget import Plot


METHODS = {"低通": "lowpass", "陷波": "notch", "旁路": "bypass"}


class FilterPlot(Plot):
    def __init__(self, parent, owner, role, **kwargs):
        self.owner, self.role, self.cached_geometry = owner, role, None
        super().__init__(parent, **kwargs)

    def _data_extent(self):
        if self.role == "spectrum" and self.owner.result is not None:
            return 0., self.owner.result.sample_rate/2
        return super()._data_extent()

    def geometry_data(self):
        values = list(super().geometry_data())
        if self.role == "spectrum":
            values[2] -= 28  # Separate right-hand gain scale, never signal units.
            values[4] = 0.  # Spectral amplitude and gain both have a true zero.
        return tuple(values)

    def redraw(self):
        super().redraw()
        if self._plot_destroyed:
            return
        self.cached_geometry = self.geometry_data()
        if self.winfo_height() >= 160:
            footer = self.find_all()[-1]
            self.itemconfigure(footer, text="左键放置/拖动滤波器 · 右键探测 · 滚轮缩放" if self.role == "spectrum"
                               else "点击/拖动定位时间 · 滚轮缩放 · R复位")
        if self.role == "spectrum":
            self.owner.draw_response()
        else:
            self.owner.draw_cursor()


class FourierFilter(ttk.Frame):
    def __init__(self, parent, scroll_class, colors, font, get_synthetic, get_recording,
                 example, pause, seek):
        super().__init__(parent)
        self.colors, self.font = colors, font
        self.get_synthetic, self.get_recording = get_synthetic, get_recording
        self.pause, self.seek = pause, seek
        self.source_kind, self.source_record, self.result = "synthetic", None, None
        self.progress, self.pending, self.dead, self.active = 0., None, False, False
        self.dirty, self.source_error, self._setting = False, False, False
        self.pending_source_kind = None
        self.method = tk.StringVar(value="低通")
        self.frequency, self.quality = tk.StringVar(value="3"), tk.StringVar(value="10")
        self.probe_frequency = tk.StringVar(value="2")
        self.source_note = tk.StringVar(value="滤波实验：尚未读取输入")
        self.status, self.inspector = tk.StringVar(), tk.StringVar()
        self.time_note = tk.StringVar()
        side = ttk.Frame(self, width=280)
        side.pack(side="left", fill="y", padx=(0, 10), pady=8)
        side.pack_propagate(False)
        scroll = scroll_class(side)
        scroll.pack(fill="both", expand=True)
        left = scroll.inner
        left.configure(padding=(10, 8))
        ttk.Label(left, text="输入 → 数字滤波器 → 输出", font=(font, 11, "bold"), wraplength=245).pack(anchor="w", pady=(3, 8))
        ttk.Button(left, text="入门：2 Hz + 7 Hz", command=example).pack(fill="x", pady=3)
        sources = ttk.Frame(left)
        sources.pack(fill="x", pady=3)
        ttk.Button(sources, text="读取叠加", command=lambda: self.load_source("synthetic")).pack(side="left", fill="x", expand=True, padx=(0, 3))
        ttk.Button(sources, text="读取实际记录", command=lambda: self.load_source("recording")).pack(side="right", fill="x", expand=True)
        ttk.Label(left, text="滤波器", font=(font, 10, "bold")).pack(anchor="w", pady=(12, 3))
        self.method_box = ttk.Combobox(left, textvariable=self.method, values=tuple(METHODS), state="readonly")
        self.method_box.pack(fill="x")
        self.method_box.bind("<<ComboboxSelected>>", lambda event: self.apply_filter())
        self.frequency_row = ttk.Frame(left)
        self.frequency_row.pack(fill="x", pady=7)
        self.frequency_label = ttk.Label(self.frequency_row, text="截止频率 / Hz")
        self.frequency_label.pack(side="left")
        frequency = NumericInput(self.frequency_row, self.frequency, SliderRange(.001, 100, bend=.1), width=9)
        frequency.pack(side="right")
        self.frequency_entry, self.frequency_slider = frequency.entry, frequency.slider
        self.quality_row = ttk.Frame(left)
        ttk.Label(self.quality_row, text="Q = 中心频率 / 带宽").pack(side="left")
        quality = NumericInput(self.quality_row, self.quality, SliderRange(.1, 100, bend=1))
        quality.pack(side="right")
        self.quality_entry = quality.entry
        self.update_button = ttk.Button(left, text="应用滤波器", command=self.apply_filter, style="Accent.TButton")
        self.update_button.pack(fill="x", pady=7)
        ttk.Label(left, text="低通使用二阶巴特沃斯；陷波抑制指定频率附近。旁路保留每个原始采样点。",
                  wraplength=245, foreground=colors["muted"]).pack(fill="x", pady=5)
        ttk.Label(left, textvariable=self.status, wraplength=245, foreground=colors["blue"]).pack(fill="x", pady=7)
        probe = ttk.Frame(left)
        probe.pack(fill="x", pady=(8, 3))
        ttk.Label(probe, text="探测频率 / Hz").pack(side="left")
        probe_input = NumericInput(probe, self.probe_frequency, SliderRange(0, 100, bend=.1))
        probe_input.pack(side="right")
        self.probe_slider = probe_input.slider
        ttk.Button(left, text="查看增益与相移", command=self.inspect_frequency).pack(fill="x", pady=3)
        range_bar = ttk.Frame(left)
        range_bar.pack(fill="x", pady=4)
        ttk.Button(range_bar, text="聚焦主频", command=self.focus_spectrum).pack(side="left")
        ttk.Button(range_bar, text="显示全频", command=lambda: self.frequency_plot.reset_view()).pack(side="right")
        ttk.Label(left, textvariable=self.inspector, wraplength=245).pack(fill="x", pady=5)
        ttk.Label(left, text="时域和频谱来自实际因果滤波，包含启动暂态。增益/相移解释稳态；滤波后与输入的差不是测量误差。",
                  wraplength=245, foreground=colors["muted"]).pack(fill="x", pady=8)
        right = ttk.Frame(self)
        right.pack(side="left", fill="both", expand=True, pady=8)
        ttk.Label(right, textvariable=self.time_note, foreground=colors["blue"]).pack(fill="x", pady=(0, 4))
        self.viewport = tk.Canvas(right, highlightthickness=0, bg=colors["bg"])
        self.viewport.pack(side="left", fill="both", expand=True)
        self.scrollbar = ttk.Scrollbar(right, orient="vertical", command=self.viewport.yview)
        self.scrollbar.pack(side="right", fill="y")
        self.viewport.configure(yscrollcommand=self.scrollbar.set)
        self.plot_frame = ttk.Frame(self.viewport)
        self.window = self.viewport.create_window(0, 0, window=self.plot_frame, anchor="nw")
        self.plot_frame.bind("<Configure>", lambda event: self.viewport.configure(scrollregion=self.viewport.bbox("all")))
        self.viewport.bind("<Configure>", self.resize)
        self.time_plot = FilterPlot(self.plot_frame, self, "time", title="滤波前后 · 时域", unit="原始信号单位", height=220, include_zero=False)
        self.time_plot.pack(fill="x", pady=(0, 7))
        self.frequency_plot = FilterPlot(self.plot_frame, self, "spectrum", title="前后频谱 + 滤波器增益", unit="左：振幅  右：增益",
                                         x_name="f", x_unit="Hz", height=220)
        self.frequency_plot.pack(fill="x")
        self.canvas = self.frequency_plot
        self.regions = {}
        for sequence in ("<ButtonPress-1>", "<B1-Motion>", "<ButtonRelease-1>"):
            self.time_plot.bind(sequence, self.drag_time)
            self.frequency_plot.bind(sequence, self.place_filter)
        self.frequency_plot.bind("<ButtonPress-3>", self.probe_at)
        self.frequency_plot.bind("<B3-Motion>", self.probe_at)
        self.frequency_plot.bind("<ButtonRelease-3>", lambda event: "break")
        for entry in (self.frequency_entry, self.quality_entry):
            entry.bind("<Return>", lambda event: self.apply_filter())
        for var in (self.method, self.frequency, self.quality):
            var.trace_add("write", self.parameters_changed)
        self.bind("<Destroy>", lambda event: self.shutdown() if event.widget is self else None, add="+")

    def resize(self, event):
        self.viewport.itemconfigure(self.window, width=event.width)
        height = max(145, (event.height-8)//2)
        for plot in (self.time_plot, self.frequency_plot):
            if int(float(plot.cget("height"))) != height:
                plot.configure(height=height)

    def parameters_changed(self, *_):
        if self._setting:
            return
        self.dirty = True
        self.status.set("参数待应用；图中仍为上次已应用的结果。")
        self.frequency_label.configure(text="中心频率 / Hz" if self.method.get() == "陷波" else "截止频率 / Hz")
        if self.method.get() == "陷波":
            self.quality_row.pack(fill="x", before=self.update_button)
        else:
            self.quality_row.pack_forget()
        bypass = self.method.get() == "旁路"
        self.frequency_entry.configure(state="disabled" if bypass else "normal")
        self.frequency_slider.state(["disabled" if bypass else "!disabled"])

    def parameters(self):
        kind = METHODS.get(self.method.get())
        if kind is None:
            raise ValueError("请选择低通、陷波或旁路。")
        return kind, float(self.frequency.get()) if kind != "bypass" else 0., float(self.quality.get()) if kind == "notch" else 10.

    def load_source(self, kind, reset=True):
        self.pause()
        self.cancel_pending()
        try:
            if kind not in ("synthetic", "recording"):
                raise ValueError("请选择叠加信号或实际记录。")
            data = self.get_synthetic() if kind == "synthetic" else self.get_recording()
            if data is None:
                raise ValueError("暂无记录，请先采集或导入数据。")
            candidate = copy.deepcopy(data)
            t, y = candidate["t"], candidate["signal"]
            mode, frequency, quality = self.parameters()
            if mode != "bypass" and len(t) >= 2 and t[-1] > t[0]:
                nyquist = (len(t)-1)/(t[-1]-t[0])/2
                if math.isfinite(frequency) and not 0 < frequency < nyquist:
                    frequency = nyquist*.2
            result = filter_experiment(t, y, mode, frequency, quality)
            self.source_kind, self.source_record = kind, candidate
            ceiling = result.sample_rate / 2
            self.frequency_slider.set_limits(SliderRange(ceiling * 1e-6, ceiling * (1 - 1e-8), bend=ceiling * .01))
            self.probe_slider.set_limits(SliderRange(0, ceiling, step=ceiling / 600))
            self._setting = True
            if mode != "bypass":
                self.frequency.set(f"{frequency:.10g}")
            self._setting = False
            self.source_note.set(f"滤波输入：{candidate.get('name', '记录')} · {len(t):,} 点 · {result.sample_rate:.6g} Hz · {'合成信号' if kind == 'synthetic' else '实际记录快照'}")
            self.commit(result)
            self.time_plot.reset_view()
            self.focus_spectrum()
            if reset:
                self.seek(0.)
            return True
        except (ValueError, TypeError, KeyError, OverflowError) as exc:
            self.source_error = True
            self.pending_source_kind = kind if kind in ("synthetic", "recording") else None
            self.status.set(f"读取失败：{exc} 图中仍为上次已应用快照。")
            return False
        finally:
            self._setting = False

    def apply_filter(self):
        self.pause()
        self.cancel_pending()
        if self.pending_source_kind is not None:
            return self.load_source(self.pending_source_kind, reset=False)
        try:
            if self.source_record is None:
                raise ValueError("请先读取输入信号。")
            kind, frequency, quality = self.parameters()
            result = filter_experiment(self.source_record["t"], self.source_record["signal"], kind, frequency, quality)
            self.commit(result)
            return True
        except (ValueError, TypeError, OverflowError) as exc:
            self.dirty = True
            self.status.set(f"未应用：{exc} 图中仍为上次已应用结果。")
            return False

    def commit(self, result):
        self.result, self.dirty, self.source_error = result, False, False
        self.pending_source_kind = None
        p = self.colors
        name = "旁路" if result.kind == "bypass" else f"二阶低通 fc={result.frequency:.5g} Hz" if result.kind == "lowpass" else f"陷波 f₀={result.frequency:.5g} Hz，Q={result.quality:.4g}"
        self.time_plot.title = name + " · 时域"
        self.time_plot.set_data([("输入 · 虚线", p["orange"], result.t, result.input, True),
                                 ("输出 · 实线", p["blue"], result.t, result.output, False)])
        self.frequency_plot.set_data([("输入频谱", p["orange"], result.frequencies, result.input_amplitude, True),
                                      ("输出频谱", p["blue"], result.frequencies, result.output_amplitude, False)])
        self.status.set(f"已应用：{name}\n采样率 {result.sample_rate:.6g} Hz；频率须满足 0 < f < {result.sample_rate/2:.6g} Hz。\nFFT 包含整段启动过程；前后谱线的差异可与紫色稳态增益对照。")
        self.inspect_frequency()
        self.set_progress(self.progress)

    def inspect_frequency(self):
        if self.result is None:
            return
        try:
            frequency = float(self.probe_frequency.get())
            value = complex(response_at(self.result, frequency))
            gain, phase = abs(value), float(np.angle(value, deg=True))
            description = "相位无意义（增益近零）" if gain < 1e-10 else f"相移 {phase:+.2f}°"
            self.inspector.set(f"{frequency:.5g} Hz：增益 {gain:.5g}（保留 {gain*100:.2f}% 振幅）\n{description}\n稳态：A′ = A × 增益；φ′ = φ + 相移。")
        except (ValueError, TypeError) as exc:
            self.inspector.set(f"探测未更新：{exc}")

    def focus_spectrum(self):
        if self.result is None:
            return
        result = self.result
        amplitudes = result.input_amplitude[1:]
        strongest = float(np.max(amplitudes))
        significant = np.flatnonzero(amplitudes >= strongest*.03)+1 if strongest > 0 else np.array([], dtype=int)
        end = max(result.sample_rate/100, result.frequency or 0.,
                  float(result.frequencies[significant[-1]]) if len(significant) else 0.)*1.6
        self.frequency_plot.set_view_range(0., min(result.sample_rate/2, end))

    def draw_response(self):
        if not hasattr(self, "frequency_plot") or self.result is None:
            return
        plot, r, p = self.frequency_plot, self.result, self.colors
        geometry = plot.cached_geometry
        if geometry is None:
            return
        left, top, right, bottom, *_ = geometry
        xmin, xmax = plot.visible_x_range()
        self.regions["spectrum"] = (left, top, right, bottom, xmin, xmax)
        # Evaluate the visible range, including an exact narrow notch center.
        # This also keeps gain visible after deeply zooming between FFT bins.
        frequencies = np.linspace(xmin, xmax, 513)
        if r.frequency is not None and xmin <= r.frequency <= xmax:
            frequencies = np.unique(np.r_[frequencies, r.frequency])
        gains = abs(response_at(r, frequencies))
        if len(frequencies) > 1:
            xs = left+(frequencies-xmin)/(xmax-xmin)*(right-left)
            ys = bottom-gains/1.12*(bottom-top)
            plot.create_line(*np.column_stack((xs, ys)).ravel().tolist(), fill=p["purple"], width=2, tags="filter_gain")
        for gain in (0., .5, 1.):
            yy = bottom-gain/1.12*(bottom-top)
            plot.create_text(right+5, yy, text=f"{gain*100:g}%", anchor="w", fill=p["purple"], font=(self.font, 8), tags="filter_gain_axis")
        if r.frequency is not None and xmin <= r.frequency <= xmax:
            x = left+(r.frequency-xmin)/(xmax-xmin)*(right-left)
            plot.create_line(x, top, x, bottom, fill=p["green"], width=2, dash=(4, 3), tags="filter_marker")
            plot.create_text(x+4, top+3, text=f"{'fc' if r.kind == 'lowpass' else 'f₀'}={r.frequency:.4g}", anchor="nw", fill=p["green"], font=(self.font, 9), tags="filter_marker_label")

    def set_progress(self, progress):
        self.progress = max(0., min(1., float(progress)))
        if self.result is not None:
            sample = min(len(self.result.t)-1, int(self.progress*(len(self.result.t)-1)))
            self.frame = {"sample": sample, "t": float(self.result.t[sample]),
                          "input": float(self.result.input[sample]), "output": float(self.result.output[sample])}
            self.time_note.set(f"t = {self.frame['t']:.4g} s · 输入 {self.frame['input']:+.5g} → 输出 {self.frame['output']:+.5g} · 差 {self.frame['input']-self.frame['output']:+.4g}")
        self.draw_cursor()

    def draw_cursor(self):
        if not hasattr(self, "time_plot") or self.result is None:
            return
        plot = self.time_plot
        plot.delete("filter_cursor")
        if plot.cached_geometry is None:
            return
        left, top, right, bottom, lo, hi, _ = plot.cached_geometry
        xmin, xmax = plot.visible_x_range()
        self.regions["time"] = (left, top, right, bottom, xmin, xmax)
        index = min(len(self.result.t)-1, int(self.progress*(len(self.result.t)-1)))
        seconds = self.result.t[index]
        if not xmin <= seconds <= xmax:
            return
        x = left+(seconds-xmin)/(xmax-xmin)*(right-left)
        plot.create_line(x, top, x, bottom, fill=self.colors["green"], dash=(4, 3), tags="filter_cursor")
        for value, color, tag in ((self.result.input[index], "orange", "filter_input_point"),
                                   (self.result.output[index], "blue", "filter_output_point")):
            y = bottom-(value-lo)/(hi-lo)*(bottom-top)
            plot.create_oval(x-4, y-4, x+4, y+4, fill=self.colors[color], outline=self.colors["card"],
                             tags=("filter_cursor", tag))

    def drag_time(self, event):
        if self.result is not None and "time" in self.regions:
            left, top, right, bottom, xmin, xmax = self.regions["time"]
            if top <= event.y <= bottom:
                seconds = xmin+max(0., min(1., (event.x-left)/(right-left)))*(xmax-xmin)
                self.seek(seconds/max(self.result.t[-1], 1e-300))
        return "break"

    def place_filter(self, event):
        if self.result is None or "spectrum" not in self.regions or self.method.get() == "旁路":
            return "break"
        left, top, right, bottom, xmin, xmax = self.regions["spectrum"]
        if not top <= event.y <= bottom:
            return "break"
        self.pause()
        nyquist = self.result.sample_rate/2
        frequency = xmin+max(0., min(1., (event.x-left)/(right-left)))*(xmax-xmin)
        frequency = max(self.result.sample_rate*1e-6, min(nyquist*(1-1e-7), frequency))
        self.frequency.set(f"{frequency:.8g}")
        self.cancel_pending()
        if self.active and not self.dead:
            self.pending = self.after(70, self.apply_filter)
        return "break"

    def probe_at(self, event):
        if "spectrum" in self.regions:
            left, top, right, bottom, xmin, xmax = self.regions["spectrum"]
            if top <= event.y <= bottom:
                self.probe_frequency.set(f"{xmin+max(0., min(1., (event.x-left)/(right-left)))*(xmax-xmin):.8g}")
                self.inspect_frequency()
        return "break"

    def cancel_pending(self):
        if self.pending is not None:
            self.after_cancel(self.pending)
            self.pending = None

    def set_active(self, active):
        self.active = active
        if not active:
            self.cancel_pending()

    def synthetic_changed(self):
        if self.source_kind == "synthetic" and self.pending_source_kind in (None, "synthetic"):
            self.load_source("synthetic", reset=False)

    def export_rows(self):
        if self.result is None or self.dirty or self.source_error:
            raise ValueError("请先成功读取输入并应用滤波参数，再导出。")
        return zip(self.result.t, self.result.input, self.result.output)

    def reset(self):
        self.method.set("低通")
        self.frequency.set("3")
        self.quality.set("10")
        self.probe_frequency.set("2")
        self.load_source("synthetic")

    def shutdown(self):
        self.dead = True
        self.cancel_pending()
