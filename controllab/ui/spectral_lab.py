"""Record-backed window, Welch and time-frequency tools; no device access."""
import csv
import tkinter as tk
from tkinter import filedialog, ttk

from controllab.ui.parameter_slider import NumericInput, SliderRange
from pathlib import Path
import numpy as np
from controllab.core.spectral_analysis import analyze_spectrum, band_power
from controllab.ui.cached_notebook import CachedNotebook


class SpectralLab(ttk.Frame):
    def __init__(self, parent, plot_class, colors, font, get_data, close):
        super().__init__(parent)
        self.get_data, self.colors, self.font = get_data, colors, font
        self.result = None
        self.applied_settings = None
        self.window = tk.StringVar(value="hann")
        self.segment = tk.StringVar(value="128")
        self.remove_mean = tk.BooleanVar(value=False)
        self.note = tk.StringVar(value="读取当前记录；原始样本保持不变。")
        self.band_low, self.band_high = tk.StringVar(value="0"), tk.StringVar(value="5")
        top = ttk.Frame(self)
        top.pack(fill="x", pady=5)
        ttk.Button(top, text="← 返回数据处理", command=close).pack(side="left")
        ttk.Button(top, text="读取当前记录", command=self.refresh).pack(side="left", padx=5)
        ttk.Button(top, text="导出幅值与功率谱", command=self.export).pack(side="right")
        options = ttk.Frame(self)
        options.pack(fill="x", pady=5)
        ttk.Label(options, text="分析窗").pack(side="left")
        ttk.Combobox(options, textvariable=self.window, values=("hann", "boxcar"), state="readonly", width=8).pack(side="left", padx=5)
        ttk.Label(options, text="每段点数").pack(side="left")
        segment = NumericInput(options, self.segment, SliderRange(4, 150000, 1, bend=16))
        segment.pack(side="left", padx=5)
        self.segment_slider = segment.slider
        ttk.Checkbutton(options, text="明确去均值", variable=self.remove_mean).pack(side="left", padx=5)
        ttk.Button(options, text="重新分析", command=self.refresh).pack(side="left")
        self.tabs = CachedNotebook(self)
        self.tabs.pack(fill="both", expand=True)
        self.plots = {}
        for key, label, title, unit in (("amplitude", "窗函数与幅值", "单边幅值谱（已作窗增益校正）", "原始单位"),
                                        ("psd", "Welch 噪声功率", "分段平均功率谱密度", "原始单位² / Hz")):
            page = ttk.Frame(self.tabs)
            self.tabs.add(page, text=label)
            self.plots[key] = plot_class(page, title, unit, x_name="f", x_unit="Hz", include_zero=True)
            self.plots[key].pack(fill="both", expand=True)
        heat = ttk.Frame(self.tabs)
        self.tabs.add(heat, text="频率何时出现")
        self.heat = tk.Canvas(heat, background=colors["card"], highlightthickness=0)
        self.heat.pack(fill="both", expand=True)
        self.heat.bind("<Configure>", lambda event: self.draw_heat())
        band = ttk.Frame(self)
        band.pack(fill="x", pady=5)
        ttk.Label(band, text="积分功率频带 / Hz").pack(side="left")
        self.band_sliders = []
        for var in (self.band_low, self.band_high):
            field = NumericInput(band, var, SliderRange(0, 100, bend=.1))
            field.pack(side="left", padx=4)
            self.band_sliders.append(field.slider)
        ttk.Button(band, text="计算频带功率", command=self.measure_band).pack(side="left")
        ttk.Label(self, textvariable=self.note, wraplength=960, justify="left").pack(fill="x", pady=5)

    def refresh(self):
        try:
            data = self.get_data()
            if not data:
                raise ValueError("请先采集或导入数据。")
            candidate = analyze_spectrum(data["t"], data["signal"], window=self.window.get(),
                                         segment=int(self.segment.get()), remove_mean=self.remove_mean.get())
        except (ValueError, TypeError) as exc:
            self.note.set("未更新："+str(exc))
            return False
        self.result = candidate
        self.segment_slider.set_limits(SliderRange(4, max(4, len(candidate["raw"])), 1, bend=16))
        for slider in self.band_sliders:
            slider.set_limits(SliderRange(0, candidate["fs"] / 2, bend=candidate["fs"] / 200))
        self.applied_settings = (self.window.get(), self.segment.get(), self.remove_mean.get())
        c = self.colors
        self.plots["amplitude"].set_data([("当前窗", c["blue"], candidate["frequency"], candidate["amplitude"], False),
            ("矩形窗原始对照", c["orange"], candidate["frequency"], candidate["rectangular_amplitude"] if not self.remove_mean.get() else np.r_[0., candidate["rectangular_amplitude"][1:]], True)])
        self.plots["psd"].set_data([("Welch PSD", c["blue"], candidate["psd_frequency"], candidate["psd"], False)])
        self.note.set(f"来源：{data.get('name','记录')} · {len(candidate['raw'])} 点 · {candidate['fs']:.5g} Hz · 分段 Δf={candidate['frequency_resolution']:.5g} Hz\n"
                      f"原始均值 {candidate['mean']:.6g}，标准差 {candidate['standard_deviation']:.6g}。"
                      "时频图使用重叠窗口；缩短窗口会提高时间定位能力、降低频率分辨能力。窗函数减弱泄漏但会展宽谱峰；功率与幅值采用不同单位。")
        if candidate["constant"]:
            self.note.set("整段原始读数完全相同。明确去均值后为零；保留直流时的加窗邻近频率来自窗形，不代表真实振动。"+self.note.get())
        self.draw_heat()
        return True

    def measure_band(self):
        try:
            if self.result is None:
                raise ValueError("请先分析当前记录。")
            power = band_power(self.result, self.band_low.get(), self.band_high.get())
            self.note.set(f"{self.band_low.get()}～{self.band_high.get()} Hz 频带功率 {power:.6g} 原始单位²；频带 RMS {np.sqrt(power):.6g}。含直流时不等于纯噪声。")
            return power
        except (ValueError, TypeError) as exc:
            self.note.set("未计算："+str(exc))

    def draw_heat(self):
        self.heat.delete("all")
        if self.result is None:
            return
        r, canvas = self.result, self.heat
        w, h = max(200, canvas.winfo_width()), max(170, canvas.winfo_height())
        power = r["time_power"]
        db = 10*np.log10(np.maximum(power, 1e-30))
        high = float(np.max(db))
        low = max(float(np.min(db)), high-80)
        intensity = np.clip((db-low)/max(high-low, 1e-9), 0, 1)[::-1]
        rgb = np.stack((intensity*232, intensity*237, 60+intensity*90), axis=-1).astype(np.uint8)
        width, height = w-95, h-85
        rows = np.linspace(0, rgb.shape[0]-1, height).astype(int)
        columns = np.linspace(0, rgb.shape[1]-1, width).astype(int)
        pixels = rgb[rows[:, None], columns[None, :]]
        ppm = f"P6\n{width} {height}\n255\n".encode("ascii")+pixels.tobytes()
        self._image = tk.PhotoImage(data=ppm, format="PPM", master=canvas)
        canvas.create_image(65, 35, image=self._image, anchor="nw")
        for y, label in ((35, f"{r['time_frequency'][-1]:.4g}"), (h-50, "0 Hz")):
            canvas.create_text(60, y, text=label, anchor="ne", font=(self.font, 9))
        canvas.create_text(65, 12, anchor="nw", text=f"窗内功率密度 / dB（参考 1 原始单位²/Hz）：颜色范围 {low:.1f}～{high:.1f}")
        for x, value in ((65, r["time_centers"][0]), (w-30, r["time_centers"][-1])):
            canvas.create_text(x, h-42, text=f"{value:.4g} s", anchor="nw" if x == 65 else "ne")

    def export(self):
        if self.result is None:
            self.note.set("先分析当前记录再导出。")
            return
        if self.applied_settings != (self.window.get(), self.segment.get(), self.remove_mean.get()):
            self.note.set("设置已经变化，请先重新分析再导出，避免把旧结果当作新设置。")
            return
        path = filedialog.asksaveasfilename(parent=self, defaultextension=".csv", initialfile="spectral_analysis.csv")
        if not path:
            return
        try:
            r = self.result
            with Path(path).open("w", newline="", encoding="utf-8-sig") as stream:
                writer = csv.writer(stream)
                writer.writerow(("kind", "frequency_hz", "value", "unit"))
                writer.writerows(("amplitude", f, v, "signal_unit") for f, v in zip(r["frequency"], r["amplitude"]))
                writer.writerows(("psd", f, v, "signal_unit_squared_per_hz") for f, v in zip(r["psd_frequency"], r["psd"]))
            self.note.set("已导出："+path)
        except OSError as exc:
            self.note.set("导出失败："+str(exc))
