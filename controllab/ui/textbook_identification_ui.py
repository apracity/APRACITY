"""The motor-model and measured-frequency panels in the identification workspace."""

from __future__ import annotations

import math
import tkinter as tk
from tkinter import ttk

import numpy as np

from controllab.core.textbook_identification import measured_bode, motor_response
from controllab.ui.frequency_plot import FrequencyPlot
from controllab.ui.loading import LatestCalculation, LoadingProgress
from controllab.ui.parameter_slider import NumericInput, SliderRange


class MotorModelPanel(ttk.Frame):
    FIELDS = (
        ("R / Ω", "2", SliderRange(.05, 20, bend=.25)),
        ("L / H", "0.006", SliderRange(.0001, .5, bend=.003)),
        ("Kₑ / V·s/rad", "0.08", SliderRange(.001, 2, bend=.05)),
        ("Kₜ / N·m/A", "0.08", SliderRange(.001, 2, bend=.05)),
        ("J / kg·m²", "0.004", SliderRange(1e-6, .2, bend=.001)),
        ("b / N·m·s/rad", "0.01", SliderRange(0, .5, bend=.005)),
        ("阶跃电压 / V", "1", SliderRange(-48, 48, .1, bend=2)),
    )

    def __init__(self, parent, plot_class, colors):
        super().__init__(parent, padding=(0, 8, 0, 0))
        self.colors = colors
        self._update_id = None
        ttk.Label(self, text="直流电机 · 状态 x = [i, ω]ᵀ，输入 V，输出 ω",
                  style="Card.TLabel").pack(fill="x", pady=(0, 4))
        ttk.Label(self, text="L·di/dt = V − Ri − Kₑω     J·dω/dt = Kₜi − bω     "
                  "（负载力矩为 0）", foreground=colors["muted"]).pack(fill="x")
        settings = ttk.Frame(self)
        settings.pack(fill="x", pady=8)
        self.values = []
        for index, (label, default, limits) in enumerate(self.FIELDS):
            value = tk.StringVar(self, value=default)
            self.values.append(value)
            field = ttk.Frame(settings)
            field.grid(row=index//4, column=index%4, sticky="w", padx=(0, 12), pady=(0, 4))
            ttk.Label(field, text=label).pack(side="left", padx=(0, 6))
            control = NumericInput(field, value, limits, width=8, on_change=self.schedule)
            control.pack(side="left")
            control.entry.bind("<Return>", self.refresh)
        ttk.Button(settings, text="更新模型", command=self.refresh).grid(row=1, column=3, sticky="w")
        self.info = tk.StringVar(self)
        summary = ttk.Label(self, textvariable=self.info, foreground=colors["muted"], justify="left")
        summary.pack(fill="x", pady=(0, 8))
        self.bind("<Configure>", lambda event: summary.configure(wraplength=max(280, event.width-8)))
        self.plot = plot_class(self, "电压阶跃下的转速响应", "rad/s", height=235)
        self.plot.pack(fill="both", expand=True)
        self.bind("<Destroy>", self._destroy, add="+")
        self.refresh()

    def schedule(self):
        self._cancel_update()
        self._update_id = self.after(110, self.refresh)

    def _cancel_update(self):
        if self._update_id is not None:
            self.after_cancel(self._update_id)
            self._update_id = None

    def _destroy(self, event):
        if event.widget is self:
            self._cancel_update()

    def refresh(self, event=None):
        self._cancel_update()
        try:
            model = motor_response(*(float(value.get()) for value in self.values))
        except (ValueError, ArithmeticError, np.linalg.LinAlgError) as exc:
            self.info.set(f"模型未更新：{exc}")
            self.plot.set_data([])
            return
        a2, a1, a0 = model["denominator"]
        kt = float(self.values[3].get())
        self.info.set(f"ω(s)/V(s) = {kt:.5g} / ({a2:.5g}s² + {a1:.5g}s + {a0:.5g})\n"
                      f"一阶近似 {model['gain']:.5g} / ({model['mechanical_tau']:.5g}s + 1)    "
                      f"τₑ = L/R = {model['electrical_tau']:.5g} s    "
                      f"τₑ/τₘ = {model['electrical_tau']/model['mechanical_tau']:.3g}")
        self.plot.view_range = None
        self.plot.set_data([
            ("完整二阶", self.colors["blue"], model["t"], model["full"], False),
            ("L≈0 一阶", self.colors["orange"], model["t"], model["approximation"], True),
        ])


class MeasuredFrequencyPanel(ttk.Frame):
    SWEEP, SINE = "扫频 FFT", "稳态正弦"

    def __init__(self, parent, colors, selected_data, open_loop, start, end, load_sweep):
        super().__init__(parent, padding=(0, 8, 0, 0))
        self.colors, self.selected_data, self.open_loop = colors, selected_data, open_loop
        self.mode = tk.StringVar(self, value=self.SWEEP)
        self.tone = tk.StringVar(self, value="1")
        self.info = tk.StringVar(self)
        self._points = {}
        self._worker = LatestCalculation(self, self._complete)

        bar = ttk.Frame(self)
        bar.pack(fill="x")
        mode = ttk.Combobox(bar, textvariable=self.mode, values=(self.SWEEP, self.SINE), width=12, state="readonly")
        mode.pack(side="left", padx=(0, 9))
        mode.bind("<<ComboboxSelected>>", self._mode_changed)
        self.tone_field = ttk.Frame(bar)
        ttk.Label(self.tone_field, text="正弦频率 / Hz").pack(side="left", padx=(0, 4))
        self.tone_input = NumericInput(self.tone_field, self.tone, SliderRange(.01, 100, bend=.1), width=7)
        self.tone_input.pack(side="left")
        self.tone_input.entry.bind("<Return>", self.calculate)
        ttk.Button(bar, text="计算实测频响", command=self.calculate, style="Accent.TButton").pack(side="right")
        ttk.Button(bar, text="载入扫频示例", command=load_sweep).pack(side="right", padx=8)
        self.progress = LoadingProgress(bar)

        window = ttk.Frame(self)
        window.pack(fill="x", pady=(8, 4))
        self.interval_sliders = []
        for title, value in (("起点 / s", start), ("终点 / s", end)):
            ttk.Label(window, text=title).pack(side="left", padx=(0, 4))
            field = NumericInput(window, value, SliderRange(0, 1, .001))
            field.pack(side="left", padx=(0, 10))
            self.interval_sliders.append(field.slider)
        ttk.Checkbutton(window, text="开环记录", variable=open_loop).pack(side="left")
        self.clear_button = ttk.Button(window, text="清空正弦频点", command=self.clear)
        note = ttk.Label(self, textvariable=self.info, foreground=colors["muted"], justify="left")
        note.pack(fill="x", pady=(0, 6))
        self.bind("<Configure>", lambda event: note.configure(wraplength=max(280, event.width-8)))
        figures = ttk.Frame(self)
        figures.pack(fill="both", expand=True)
        figures.columnconfigure((0, 1), weight=1, uniform="bode")
        figures.rowconfigure(0, weight=1)
        self.magnitude = FrequencyPlot(figures, "实测幅频", "|Y/U| / dB", colors=colors, width=352, height=213)
        self.magnitude.grid(row=0, column=0, sticky="nsew", padx=(0, 5))
        self.phase = FrequencyPlot(figures, "实测相频", "∠Y − ∠U / °", colors=colors, width=352, height=213)
        self.phase.grid(row=0, column=1, sticky="nsew", padx=(5, 0))
        self._tone_trace = self.tone.trace_add("write", self.invalidate)
        self._mode_changed()

    def set_record(self, t):
        self.invalidate()
        if len(t) >= 2:
            dt = (float(t[-1]) - float(t[0])) / (len(t) - 1)
            if math.isfinite(dt) and dt > 0:
                hi = .49/dt
                self.tone_input.slider.set_limits(SliderRange(min(.01, hi/100), hi, bend=min(.1, hi/2)))
        if self.mode.get() == self.SINE:
            self._show_points()

    def invalidate(self, *_):
        self._worker.invalidate()
        self.progress.finish()
        if self.mode.get() == self.SINE:
            self.info.set(f"已记录 {len(self._points)} 个频点。截取稳态区间内至少三个周期，用同一对象和工况的记录逐点计算。")
        else:
            if self.magnitude.series:
                self._plot([], [], [], "")
            self.info.set("选择开环扫频记录，使用实际输入 u 和原始 y 计算 G(jω) = Y(jω)/U(jω)。")

    def _mode_changed(self, event=None):
        if self.mode.get() == self.SINE:
            self.tone_field.pack(side="left")
            self.clear_button.pack(side="right")
            self._show_points()
        else:
            self.tone_field.pack_forget()
            self.clear_button.pack_forget()
        self.invalidate()

    def select_sweep(self):
        self.mode.set(self.SWEEP)
        self._mode_changed()

    def calculate(self, event=None):
        self.invalidate()
        try:
            if not self.open_loop.get():
                raise ValueError("请核对记录并勾选开环。")
            tone = float(self.tone.get()) if self.mode.get() == self.SINE else None
            record = self.selected_data()
        except (ValueError, TypeError) as exc:
            self.info.set(f"频响未计算：{exc}")
            return
        self.info.set("正在从实测 u/y 计算幅值比和相位差…")
        self.progress.begin()
        self._worker.submit(measured_bode, record["t"], record["u"], record["y"], tone, context=tone)

    def _complete(self, tone, result, error):
        self.progress.finish()
        if error is not None:
            self.info.set(f"频响未计算：{error}")
            return
        if tone is None:
            f = result["frequency"]
            # Bound redraw work for dense spectra in the native canvas.
            samples = np.unique(f.searchsorted(np.geomspace(f[0], f[-1], min(400, len(f)))).clip(0, len(f)-1))
            self._plot(f[samples], result["gain_db"][samples], result["phase_deg"][samples], "扫频 Y/U")
            self.info.set(f"{len(f):,} 个有效频点。{result['note']}")
        else:
            gain, phase = float(result["gain_db"][0]), float(result["phase_deg"][0])
            self._points[tone] = gain, phase
            self._show_points()
            self.info.set(f"{tone:.4g} Hz / {gain:.3g} dB / {phase:.3g}°    已记录 {len(self._points)} 点。{result['note']}")

    def _show_points(self):
        frequencies = sorted(self._points)
        gain = [self._points[f][0] for f in frequencies]
        phase = np.rad2deg(np.unwrap(np.deg2rad([self._points[f][1] for f in frequencies])))
        self._plot(frequencies, gain, phase, "稳态正弦实测")

    def _plot(self, frequency, gain, phase, label):
        for plot, values in ((self.magnitude, gain), (self.phase, phase)):
            plot.set_data([(label, self.colors["blue"], frequency, values, False)] if len(frequency) else [])

    def clear(self):
        self._points.clear()
        self._plot([], [], [], "")
        self.invalidate()

    def shutdown(self):
        self.tone.trace_remove("write", self._tone_trace)
        self.progress.finish()
        self._worker.close()
        self._worker = None
