"""Modeless modern-control laboratory opened from the control simulation toolbar."""
import math
import time
import tkinter as tk
from tkinter import ttk
import webbrowser

from controllab.core.modern_lab import DT
from controllab.ui.modern_experiments import EXPERIMENTS, Number, _charts, sample_readout
from controllab.ui.design_theme import PALETTE as P
from controllab.ui.modern_diagrams import Diagram
from controllab.ui.loading import LatestCalculation, LoadingProgress
from controllab.ui.modern_lessons import LESSONS
from controllab.ui.parameter_slider import ParameterSlider


LEARNING_PATH = (
    ("状态方程", "状态建模"),
    ("可控性与可观性", "系统判别"),
    ("反馈与观测器", "反馈设计"),
    ("Kalman 估计", "状态估计"),
    ("滑台轨迹与前馈", "轨迹与前馈"),
    ("单摆与线性化", "非线性"),
)
FIELDS = {topic: EXPERIMENTS[topic].fields for topic, _ in LEARNING_PATH}


def _options(choices):
    options = {}
    for item in choices:
        label, value = item if isinstance(item, tuple) else (item, item)
        options[str(label)] = value
    return options


class ModernLab(tk.Toplevel):
    def __init__(self, parent):
        super().__init__(parent)
        self.title("现代控制实验 · ControlLab")
        self.geometry(f"{min(1160,self.winfo_screenwidth()-32)}x{min(760,self.winfo_screenheight()-85)}")
        self.minsize(850, 535)
        self.configure(bg=P["bg"])
        self.after_id = None
        self._compute_id = None
        self.calculation = LatestCalculation(self, self._finished)
        self.index = 0
        self.figures = []
        self.plotted_topic = None
        self.detailed = tk.BooleanVar(self, value=False)
        self.model = tk.StringVar(self, value=next(iter(FIELDS)))
        self.lesson = tk.StringVar(self, value=EXPERIMENTS[self.model.get()].lesson)
        self.progress = tk.DoubleVar(self)
        self.play_text = tk.StringVar(self, value="播放")
        self.sample_text = tk.StringVar(self)
        self.saved_choices = {topic: {} for topic in FIELDS}
        self.notebook = ttk.Notebook(self)
        self.notebook.pack(fill="both", expand=True, padx=12, pady=10)
        self.lab = ttk.Frame(self.notebook, padding=6)
        self.guide = ttk.Frame(self.notebook, padding=12)
        self.notebook.add(self.lab, text="交互实验")
        self.notebook.add(self.guide, text="实验讲义")
        self._build_lab()
        self._build_guide()
        self.change_model()
        self.notebook.bind("<<NotebookTabChanged>>", self._tab_changed)
        self.bind("<Unmap>", lambda e: self.pause() if e.widget is self else None, add="+")
        self.bind("<Destroy>", self._destroyed, add="+")

    def _build_lab(self):
        path = ttk.Frame(self.lab)
        path.pack(fill="x", pady=(0, 8))
        self.path_buttons = {}
        for index, (topic, label) in enumerate(LEARNING_PATH):
            button = ttk.Button(path, text=f"{index + 1}  {label}",
                                command=lambda name=topic: self.select_experiment(name))
            button.grid(row=0, column=index, sticky="ew", padx=(0, 3))
            path.columnconfigure(index, weight=1)
            self.path_buttons[topic] = button
        side = ttk.Frame(self.lab, padding=(2, 0, 10, 0))
        side.pack(side="left", fill="y")
        self.experiment_title = ttk.Label(side, font=("Microsoft YaHei UI", 12, "bold"))
        self.experiment_title.pack(anchor="w", pady=(1, 6))
        self.params = ttk.Frame(side)
        self.params.pack(fill="x")
        self.params.columnconfigure(1, weight=1)
        self.more = ttk.Checkbutton(side, text="更多参数", variable=self.detailed, command=self.show_fields)
        self.hint = ttk.Label(
            side, wraplength=260, justify="left", foreground=P["muted"], font=("Microsoft YaHei UI", 9)
        )
        self.hint.pack(fill="x", pady=8)
        ttk.Button(side, text="读本实验讲义", command=self.open_lesson).pack(anchor="w")
        right = ttk.Frame(self.lab)
        right.pack(side="left", fill="both", expand=True)
        ttk.Label(right, text="模型仿真   ·   T = 0.02 s   ·   完整曲线与当前采样点", foreground=P["muted"]).pack(anchor="w")
        self.plots = ttk.Frame(right)
        self.plots.pack(fill="both", expand=True, pady=(4, 5))
        result_row = ttk.Frame(right)
        result_row.pack(fill="x")
        self.loading = LoadingProgress(result_row)
        self.design = ttk.Label(result_row, justify="left", font=("Microsoft YaHei UI", 9))
        self.design.pack(side="left", fill="x", expand=True)
        self.readout = ttk.Label(right, textvariable=self.sample_text, justify="left", foreground=P["blue"])
        self.readout.pack(fill="x", pady=(3, 3))
        right.bind(
            "<Configure>",
            lambda e: [
                label.configure(wraplength=max(300, e.width - 8)) for label in (self.design, self.readout)
            ],
        )
        row = ttk.Frame(right)
        row.pack(fill="x")
        ttk.Button(row, textvariable=self.play_text, command=self.toggle, width=5).pack(side="left")
        ttk.Button(row, text="单步", command=self.step, width=5).pack(side="left", padx=3)
        ttk.Button(row, text="复位", command=self.reset, width=5).pack(side="left")
        ttk.Button(row, text="恢复参数", command=self.restore_defaults).pack(side="left", padx=4)
        self.slider = ttk.Scale(row, from_=0, variable=self.progress, command=self.seek)
        self.slider.pack(side="left", fill="x", expand=True, padx=(9, 3))

    def _build_guide(self):
        row = ttk.Frame(self.guide)
        row.pack(fill="x")
        lesson_order = dict.fromkeys([*(EXPERIMENTS[topic].lesson for topic in FIELDS), *LESSONS])
        picker = ttk.Combobox(row, values=list(lesson_order), textvariable=self.lesson, state="readonly", width=24)
        picker.pack(side="left")
        picker.bind("<<ComboboxSelected>>", lambda e: self.show_lesson())
        ttk.Button(row, text="回到交互实验", command=lambda: self.notebook.select(self.lab)).pack(side="right")
        body = ttk.Frame(self.guide)
        body.pack(fill="both", expand=True, pady=8)
        self.reading = tk.Text(
            body,
            wrap="word",
            bg=P["card"],
            fg=P["ink"],
            relief="flat",
            font=("Microsoft YaHei UI", 11),
            padx=18,
            pady=10,
            spacing2=3,
        )
        bar = ttk.Scrollbar(body, command=self.reading.yview)
        bar.pack(side="right", fill="y")
        self.reading.configure(yscrollcommand=bar.set)
        self.reading.pack(fill="both", expand=True)
        self.reading.tag_configure("heading", font=("Microsoft YaHei UI", 12, "bold"), spacing1=9, spacing3=4)
        self.sources = ttk.Frame(self.guide)
        self.sources.pack(fill="x")
        self.show_lesson()

    def show_lesson(self):
        prose, sources = LESSONS[self.lesson.get()]
        self.reading.configure(state="normal")
        self.reading.delete("1.0", "end")
        for paragraph in prose.split("\n\n"):
            heading, separator, body = paragraph.partition("\n")
            if separator:
                self.reading.insert("end", heading + "\n", "heading")
                self.reading.insert("end", body + "\n")
            else:
                self.reading.insert("end", paragraph + "\n")
        self.reading.configure(state="disabled")
        self.reading.yview_moveto(0.0)
        for child in self.sources.winfo_children():
            child.destroy()
        for title, url in sources:
            ttk.Button(self.sources, text=title, command=lambda link=url: webbrowser.open(link)).pack(
                side="left", padx=3
            )

    def open_lesson(self):
        self.pause()
        self.lesson.set(EXPERIMENTS[self.model.get()].lesson)
        self.show_lesson()
        self.notebook.select(self.guide)

    def _tab_changed(self, event):
        if self.notebook.select() != str(self.lab):
            self.pause()

    def select_experiment(self, topic):
        if self.model.get() != topic:
            self.model.set(topic)
            self.change_model(background=True)

    def change_model(self, background=False):
        topic = self.model.get()
        self.pause()
        self.experiment_title.configure(text=topic)
        for name, button in self.path_buttons.items():
            button.configure(style="Accent.TButton" if name == topic else "TButton")
        for child in self.params.winfo_children():
            child.destroy()
        self.controls = {}
        self.captions = {}
        self.detailed.set(False)
        for row, (key, label, choices) in enumerate(FIELDS[topic]):
            options = None if isinstance(choices, Number) else _options(choices)
            default = f"{choices.default:g}" if options is None else next(iter(options))
            var = tk.StringVar(self, value=self.saved_choices[topic].get(key, default))
            self.captions[key] = ttk.Label(self.params, text=label, font=("Microsoft YaHei UI", 9))
            self.captions[key].grid(row=row, column=0, sticky="w", pady=1)
            if options is None:
                box = ttk.Frame(self.params)
                slider = ParameterSlider(box, var, choices.limits, self.schedule_compute, length=80)
                slider.pack(side="left", fill="x", expand=True)
                ttk.Label(box, textvariable=var, width=8, anchor="e").pack(side="right", padx=(2, 0))
            else:
                box = ttk.Combobox(self.params, state="readonly", values=list(options), textvariable=var, width=12)
                box.bind("<<ComboboxSelected>>", lambda e: self.schedule_compute())
            box.grid(row=row, column=1, sticky="ew", pady=1, padx=(5, 0))
            self.controls[key] = var, box, options
        self.hint.configure(text=EXPERIMENTS[topic].hint)
        self.more.pack_forget()
        if EXPERIMENTS[topic].advanced:
            self.more.pack(anchor="w", before=self.hint)
        self.compute(background=background)

    def show_fields(self):
        topic = self.model.get()
        spec = EXPERIMENTS[topic]
        for key, (var, box, choices) in self.controls.items():
            visible = self.detailed.get() or key not in spec.advanced
            if key in ("qy", "qv", "effort"):
                visible = visible and self.controls["method"][2][self.controls["method"][0].get()] == "lqr"
            if key == "jmax":
                visible = visible and self.controls["profile"][2][self.controls["profile"][0].get()] == "s_curve"
            for widget in (self.captions[key], box):
                if visible:
                    widget.grid()
                else:
                    widget.grid_remove()

    def schedule_compute(self):
        self.pause()
        self.calculation.invalidate()
        self.loading.finish()
        self._cancel_compute()
        self._compute_id = self.after(150, lambda: self.compute(background=True))

    def _cancel_compute(self):
        if self._compute_id is not None:
            self.after_cancel(self._compute_id)
            self._compute_id = None

    def compute(self, background=False):
        self._cancel_compute()
        self.pause()
        self.calculation.invalidate()
        self.loading.finish()
        topic = self.model.get()
        choices = {key: var.get() for key, (var, _, _) in self.controls.items()}
        self.saved_choices[topic] = choices
        values = {key: float(choices[key]) if options is None else options[choices[key]]
                  for key, (_, _, options) in self.controls.items()}
        self.show_fields()
        operation = EXPERIMENTS[topic].calculate
        if background:
            self.design.configure(text=f"正在计算 {topic}…")
            self.loading.begin()
            self.calculation.submit(operation, context=topic, **values)
        else:
            self._show_run(topic, operation(**values))

    def _finished(self, topic, run, error):
        self.loading.finish()
        if error is None:
            self._show_run(topic, run)
        else:
            self.design.configure(text=f"实验计算失败：{error}")

    def _show_run(self, topic, run):
        self.run = run
        self.slider.configure(to=len(self.run.time) - 1)
        self.design.configure(text=self.run.design)
        if self.plotted_topic == topic:
            index = self.index
            for figure in self.figures:
                figure.set_run(self.run)
            self.show(index)
            return
        self.plotted_topic = topic
        for figure in self.figures:
            figure.destroy()
        self.figures = []
        charts = _charts(topic)
        columns = len(charts) // 2
        for column in range(3):
            self.plots.columnconfigure(
                column, weight=int(column < columns), uniform="plots" if column < columns else ""
            )
        for row in (0, 1):
            self.plots.rowconfigure(row, weight=1, uniform="rows")
        for i, (title, mode, series, xunit) in enumerate(charts):
            figure = Diagram(self.plots, self.run, title, mode, series, xunit)
            figure.grid(row=i // columns, column=i % columns, sticky="nsew", padx=2, pady=2)
            self.figures.append(figure)
        self.show(0)

    def show(self, index):
        self.index = min(len(self.run.time) - 1, max(0, int(index)))
        i = self.index
        self.progress.set(i)
        for figure in self.figures:
            figure.show_sample(i)
        current = sample_readout(self.run, i)
        self.sample_text.set(f"t = {self.run.time[i]:.2f} s    {current}")

    def pause(self):
        if self.after_id is not None:
            self.after_cancel(self.after_id)
            self.after_id = None
        self.play_text.set("播放")

    def toggle(self):
        if self.plotted_topic != self.model.get():
            return
        if self.after_id is not None:
            self.pause()
            return
        if self.index == len(self.run.time) - 1:
            self.show(0)
        self.clock_start = time.monotonic() - self.run.time[self.index]
        self.play_text.set("暂停")
        self.tick()

    def tick(self):
        self.after_id = None
        self.show(math.floor((time.monotonic() - self.clock_start) / DT + 1e-8))
        if self.index == len(self.run.time) - 1:
            self.pause()
        else:
            self.after_id = self.after(30, self.tick)

    def step(self):
        self.pause()
        self.show(self.index + 1)

    def restore_defaults(self):
        self.saved_choices[self.model.get()].clear()
        self.change_model(background=True)

    def reset(self):
        self.pause()
        self.show(0)

    def seek(self, value):
        self.pause()
        self.show(round(float(value)))

    def _destroyed(self, event):
        if event.widget is self:
            self.pause()
            self._cancel_compute()
            self.calculation.close()
