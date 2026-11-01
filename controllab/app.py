from __future__ import annotations

import copy
import json
import math
import queue
import threading
import tkinter as tk
import tkinter.font as tkfont
from dataclasses import asdict
from pathlib import Path
from tkinter import filedialog, messagebox, ttk

from controllab.core.control_core import (Config, CONTROLLERS, MODELS, OBSERVERS, PRESETS, SIGNALS, Trace, csv_text, export_c,
                          metrics, simulate, SimulationCancelled)
from controllab.ui.signal_lab import SignalLab, PARAMETERS
from controllab.ui.plot_widget import Plot
from controllab.ui.cached_notebook import CachedNotebook
from controllab.ui.debug_ui import DebugPanel
from controllab.ui.identification_ui import IdentificationPanel
from controllab.io.experiment_state import load_project, save_project, validate_project
from controllab.core.data_analysis import ALGORITHMS, process_signal
from controllab.ui.design_theme import PALETTE, MONO, apply_styles
from controllab.core.parameter_adjust import adjust_numeric_text, validate_numeric_step
from controllab.ui.usage_guide import GuidancePanel
from controllab.ui.tuning_ui import TuningPanel
from controllab.ui.review_ui import ReviewPanel
from controllab.ui.health_ui import HealthPanel
from controllab.ui.frequency_ui import FrequencyPanel
from controllab.ui.control_design_ui import ControlDesignPanel
from controllab.ui.deployment_ui import DeploymentPanel
from controllab.io.experiment_report import build_report, report_filename, write_report
from controllab.paths import data_dir, resource_path

ROOT = Path(__file__).resolve().parents[1]
COLORS = PALETTE
FONT = "Microsoft YaHei UI"


def model_signature(config):
    shape = {"first": (config.tau,), "second": (config.wn, config.zeta),
             "position": (config.tau,), "double": ()}[config.model]
    return (config.model, config.gain, *shape, config.delay, config.dt)

FIELD_STEPS = {"gain":"0.1", "tau":"0.01", "wn":"0.5", "zeta":"0.05", "kp":"0.1", "ki":"0.1",
               "kd":"0.01", "tf":"0.005", "limit":"0.1", "inner_kp":"0.1", "inner_ki":"0.1",
               "rate_limit":"0.1", "qy":"1", "qv":"0.1", "effort":"0.05", "horizon":"1", "smoothness":"0.05",
               "observer_pole_factor":"0.1", "observer_q":"0.00001", "observer_r":"0.001",
               "target":"0.1", "frequency":"0.1", "dt":"0.001", "duration":"0.5", "delay":"0.01", "noise":"0.01",
               "disturbance":"0.1", "disturb_at":"0.1", "b":"0.05", "c":"0.05", "integral_separation":"0.1",
               "measurement_tf":"0.005", "measurement_quantum":"0.001"}
FIELD_BOUNDS = {"gain":(.001,100),"tau":(.0001,100),"wn":(.01,100),"zeta":(0,5),"dt":(.0001,.2),
                "duration":(.1,120),"tf":(0,10),"frequency":(.01,100),"limit":(.001,10000),"noise":(0,100),
                "delay":(0,10),"rate_limit":(.001,10000),"disturb_at":(0,120),"qy":(.001,10000),"qv":(0,10000),
                "effort":(.0001,10000),"smoothness":(0,10000),"horizon":(2,60),"target":(-10000,10000),
                "observer_pole_factor":(1.5,8),"observer_q":(1e-9,1),"observer_r":(1e-9,1e6),
                "disturbance":(-10000,10000),"kp":(0,10000),"ki":(0,10000),"kd":(0,10000),
                "inner_kp":(0,10000),"inner_ki":(0,10000),"b":(0,1),"c":(0,1),
                "integral_separation":(0,1e6), "measurement_tf":(0,10), "measurement_quantum":(0,10000)}


class ScrollPanel(ttk.Frame):
    def __init__(self, parent):
        super().__init__(parent, style="Card.TFrame")
        self.canvas = tk.Canvas(self, bg=COLORS["card"], highlightthickness=0, width=290)
        scrollbar = ttk.Scrollbar(self, orient="vertical", command=self.canvas.yview)
        self.inner = ttk.Frame(self.canvas, style="Card.TFrame", padding=(18, 10))
        window = self.canvas.create_window((0, 0), window=self.inner, anchor="nw")
        self.inner.bind("<Configure>", lambda e: self.canvas.configure(scrollregion=self.canvas.bbox("all")))
        self.canvas.bind("<Configure>", lambda e: self.canvas.itemconfigure(window, width=e.width))
        self.canvas.configure(yscrollcommand=scrollbar.set)
        scrollbar.pack(side="right", fill="y")
        self.canvas.pack(side="left", fill="both", expand=True)
        self.canvas.bind_all("<MouseWheel>", self.wheel, add="+")

    def wheel(self, event):
        widget = event.widget
        while widget is not None:
            if widget is self:
                self.canvas.yview_scroll(-int(event.delta / 120), "units")
                return
            widget = getattr(widget, "master", None)


class App(tk.Tk):
    def __init__(self):
        super().__init__()
        self.withdraw()
        self.title("经典控制实验室")
        icon = resource_path("assets", "control_lab_black_yellow.ico")
        if icon.exists():
            self.iconbitmap(str(icon))
        self.geometry("1460x940")
        self.minsize(1180, 760)
        self.configure(bg=COLORS["bg"])
        self.option_add("*Font", (FONT, 10))
        self.trace = self.baseline = self.imported = None
        self.last_config = Config()
        self.pending = None
        self._closed = False
        self._sim_generation = 0
        self._sim_results = queue.Queue()
        self._sim_thread = None
        self._sim_cancel = None
        self._sim_waiting = None
        self.model_context = ""
        self._model_offset = 0.0
        self._identified_signature = None
        self._tuning_undo = None
        self._reset_undo = None
        self._raw_import_health_record = None
        self.variables = {}
        self.entries = {}
        self.combos = {}
        self.field_labels = {}
        self.field_frames = {}
        self.field_steps, self.field_adjusters, self.step_entries = {}, {}, {}
        self.status = tk.StringVar(value="准备就绪")
        self.auto = tk.BooleanVar(value=True)
        self.styles()
        self.build_shell()
        self.build_simulation()
        self.signal_lab = SignalLab(self.pages["signal"], Plot, ScrollPanel, COLORS, FONT, self.status,
                                    on_identify=self.send_identification, on_health=self.inspect_import_mapping)
        self.signal_lab.pack(fill="both", expand=True)
        self.identification = IdentificationPanel(self.pages["data"], Plot, COLORS, FONT, self.status, self.apply_identified_model, lambda: self.show_page("signal"), on_tuning=lambda: self.open_auto_tuning(start=True))
        self.identification.pack(fill="both", expand=True)
        intake = ttk.Frame(self.pages["debug"])
        self.debug_intake = intake
        intake.pack(fill="x", pady=(0, 8))
        ttk.Button(intake, text="导入已有采集记录", command=lambda: self.guide_action("import_data")).pack(side="left")
        ttk.Button(intake, text="采样 / 时序体检", command=self.open_capture_health).pack(side="left", padx=8)
        ttk.Button(intake, text="下一步：数据处理", command=lambda: self.show_page("signal")).pack(side="right")
        self.debug_panel = DebugPanel(self.pages["debug"], Plot, COLORS, FONT, self.status, self.receive_recording, get_analysis_target=lambda: self.signal_lab.dataset)
        self.debug_panel.pack(fill="both", expand=True)
        self.review_panel = ReviewPanel(self.pages["review"], Plot, COLORS, FONT, self.status,
                                        lambda: self.signal_lab.dataset, self.import_review_recording,
                                        lambda: self.show_page("debug"), self.register_deployed_config,
                                        self.adopt_refinement)
        self.review_panel.pack(fill="both", expand=True)
        self.build_health_panels()
        self.build_usage()
        self.show_page("debug")
        session = data_dir() / "session.json"
        try:
            config = Config.from_dict(json.loads(session.read_text(encoding="utf-8"))) if session.exists() else Config()
        except (OSError, ValueError, TypeError):
            config = Config()
            self.status.set("上次参数文件无效，已载入默认实验。")
        self.set_config(config)
        self.load_step_preferences()
        self.bind("<Control-Return>", lambda e: self.run(background=True))
        self.bind("<Control-s>", lambda e: self.save_experiment())
        self.bind("<F1>", lambda e: self.show_usage())
        self.protocol("WM_DELETE_WINDOW", self.close)
        self._sim_poll_id = self.after(80, self.poll_simulation)
        self._startup_id = self.after(180, self.startup_simulation)
        self._usage_poll_id = self.after(350, self.poll_usage)
        self._reveal_id = self.after_idle(self.reveal)

    def styles(self):
        apply_styles(self,FONT)

    def build_shell(self):
        sidebar = tk.Frame(self, bg=COLORS["nav"], width=196)
        sidebar.pack(side="left", fill="y")
        sidebar.pack_propagate(False)
        emblem = tk.Canvas(sidebar,width=148,height=60,bg=COLORS["nav"],highlightthickness=0)
        emblem.pack(anchor="w",padx=24,pady=(28,12))
        emblem.create_polygon(0,0,76,0,76,39,63,52,0,52,fill=COLORS["accent"],outline="")
        emblem.create_text(37,26,text="C / L",font=(MONO,21,"bold"),fill=COLORS["ink"])
        emblem.create_line(93,0,93,52,fill=COLORS["focus"])
        emblem.create_text(108,13,text="LAB",anchor="w",font=(MONO,9),fill=COLORS["nav_muted"])
        emblem.create_text(108,37,text="01",anchor="w",font=(MONO,18,"bold"),fill=COLORS["card"])
        tk.Label(sidebar, text="经典控制实验室", bg=COLORS["nav"], fg="white", font=(FONT, 13, "bold")).pack(anchor="w", padx=24)
        tk.Label(sidebar, text="CONTROL / ANALYSIS", bg=COLORS["nav"], fg=COLORS["nav_muted"], font=(MONO, 9)).pack(anchor="w", padx=24, pady=(6, 20))
        tk.Frame(sidebar,bg=COLORS["focus"],height=1).pack(fill="x",padx=24,pady=(0,20))
        self.nav_buttons = {}
        for key, label in (("debug", "01   采集验证"), ("signal", "02   数据处理"), ("data", "03   建模辨识"),
                           ("sim", "04   控制调试"), ("review", "05   实测复盘"), ("help", "06   使用说明")):
            button = tk.Button(sidebar, text=label, command=lambda k=key: self.show_page(k), bg=COLORS["nav"], fg=COLORS["nav_muted"],
                               activebackground=COLORS["accent"], activeforeground=COLORS["ink"], relief="flat", bd=0, anchor="w",
                               highlightthickness=1,highlightbackground=COLORS["nav"],highlightcolor=COLORS["accent"],padx=18,pady=14,cursor="hand2")
            button.pack(fill="x", padx=12, pady=3)
            self.nav_buttons[key] = button
        tk.Label(sidebar, text="LOCAL / 本地运行\n\n模型 · 反馈 · 验证", justify="left", bg=COLORS["nav"], fg=COLORS["nav_muted"], font=(FONT, 9)).pack(side="bottom", anchor="w", padx=24, pady=28)
        body = ttk.Frame(self, padding=(24, 20, 24, 10))
        body.pack(side="left", fill="both", expand=True)
        header = ttk.Frame(body)
        header.pack(fill="x", pady=(0, 13))
        header.columnconfigure(0, weight=1)
        titles = ttk.Frame(header)
        titles.grid(row=0, column=0, sticky="ew")
        self.page_kicker=ttk.Label(titles,text="01 / CONTROL SIMULATION",style="Rail.TLabel",font=(MONO,9))
        self.page_kicker.pack(anchor="w",pady=(0,4))
        self.page_title = ttk.Label(titles, text="仿真实验", font=(FONT, 22, "bold"))
        self.page_title.pack(anchor="w")
        self.page_subtitle = ttk.Label(titles, text="", foreground=COLORS["muted"], wraplength=650)
        self.page_subtitle.pack(anchor="w", pady=(6, 0))
        titles.bind("<Configure>", lambda event: self.page_subtitle.configure(wraplength=max(220, event.width-10)))
        header_tools = ttk.Frame(header)
        header_tools.grid(row=0, column=1, sticky="e", padx=(12, 0))
        ttk.Button(header_tools, text="保存实验", style="Accent.TButton",command=self.save_experiment).pack(side="right", padx=(8, 0))
        ttk.Button(header_tools, text="打开实验", command=self.open_experiment).pack(side="right")
        ttk.Button(header_tools, text="怎么使用 F1", command=self.show_usage).pack(side="right", padx=(0, 8))
        reset_button = ttk.Menubutton(sidebar, text="恢复默认")
        reset_button.pack(side="bottom", fill="x", padx=18, pady=(0, 4))
        self.reset_menu = tk.Menu(reset_button, tearoff=False)
        self.reset_menu.add_command(label="当前页参数（保留数据）", command=lambda: self.reset_defaults("current"))
        self.reset_menu.add_command(label="全部实验参数（保留数据与连接）", command=lambda: self.reset_defaults("all"))
        self.reset_menu.add_separator()
        self.reset_menu.add_command(label="撤销上次恢复", command=self.undo_reset, state="disabled")
        reset_button.configure(menu=self.reset_menu)
        rule=tk.Frame(body,height=3,bg=COLORS["ink"])
        rule.pack_propagate(False)
        rule.pack(fill="x",pady=(0,14))
        tk.Frame(rule,width=90,bg=COLORS["accent"]).pack(side="left",fill="y")
        self.host = ttk.Frame(body)
        self.host.pack(fill="both", expand=True)
        self.host.rowconfigure(0, weight=1)
        self.host.columnconfigure(0, weight=1)
        self.pages = {key: ttk.Frame(self.host) for key in self.nav_buttons}
        for page in self.pages.values():
            page.grid(row=0, column=0, sticky="nsew")
        statusbar=tk.Frame(body,bg=COLORS["nav"])
        statusbar.pack(side="bottom",fill="x",pady=(12,0),before=self.host)
        self.statusbar=statusbar
        tk.Frame(statusbar,width=4,bg=COLORS["accent"]).pack(side="left",fill="y")
        tk.Label(statusbar,text="LOCAL",bg=COLORS["nav"],fg=COLORS["accent"],font=(MONO,9)).pack(side="right",padx=12,pady=7)
        tk.Label(statusbar,textvariable=self.status,bg=COLORS["nav"],fg=COLORS["card"],font=(FONT,9),anchor="w").pack(side="left",fill="x",expand=True,padx=12,pady=7)

    def reveal(self):
        self._reveal_id = None
        if not self._closed:
            self.update_idletasks()
            self.deiconify()

    def startup_simulation(self):
        self._startup_id = None
        if self._sim_generation == 0 and not self._closed:
            self.run(background=True, quiet=True)

    def show_page(self, key):
        previous = getattr(self, "current_page", None)
        if previous == key:
            return
        if key != "help":
            self._usage_page = key
        self.current_page = key
        if hasattr(self, "signal_lab"):
            self.signal_lab.fourier_page_visible(key == "signal")
        names = {"signal": ("数据处理", "对照原始与处理后波形，检查噪声与时序，再送入建模辨识。", "02 / DATA PROCESSING"),
                 "data": ("建模辨识", "自动比较常用模型，核对验证误差，一键应用模型和建议控制器。", "03 / SYSTEM IDENTIFICATION"),
                 "sim": ("控制调试", "确认辨识得到的模型与控制器，仿真通过后登记实机设置。", "04 / CONTROL DEBUGGING"),
                 "debug": ("采集验证", "USB / 蓝牙 COM 采集或导入记录，先检查数据协议、丢帧与时间。", "01 / ACQUISITION & VALIDATION"),
                 "review": ("实测复盘", "导入实际调控数据，对比仿真，再计算微调建议并进入下一轮验证。", "05 / RESPONSE REVIEW"),
                 "help": ("使用说明", "选择要做的事，直接点操作卡片；状态会跟随当前实验更新。", "06 / INTERACTIVE GUIDANCE")}
        self.page_title.configure(text=names[key][0])
        self.page_subtitle.configure(text=names[key][1])
        self.page_kicker.configure(text=names[key][2])
        if previous is not None:
            self.nav_buttons[previous].configure(bg=COLORS["nav"], fg=COLORS["nav_muted"])
        self.nav_buttons[key].configure(bg=COLORS["accent"], fg=COLORS["ink"])
        self.pages[key].tkraise()

    def section(self, parent, title, subtitle=None):
        header=ttk.Frame(parent,style="Card.TFrame")
        header.pack(fill="x",pady=(16,8))
        tk.Frame(header,width=4,bg=COLORS["accent"]).pack(side="left",fill="y",padx=(0,8))
        ttk.Label(header, text=title, style="Card.TLabel", font=(FONT, 11, "bold")).pack(side="left")
        if subtitle:
            ttk.Label(parent, text=subtitle, style="Muted.TLabel", wraplength=250).pack(anchor="w", pady=(0, 8))

    def field(self, parent, key, label):
        frame = ttk.Frame(parent, style="Card.TFrame")
        self.field_frames[key] = frame
        frame.pack(fill="x", pady=5)
        caption = ttk.Frame(frame, style="Card.TFrame")
        caption.pack(fill="x", pady=(0, 3))
        name = ttk.Label(caption, text=label, style="Card.TLabel", font=(FONT, 9))
        name.pack(side="left")
        self.field_labels[key] = name
        step = tk.StringVar(value=FIELD_STEPS[key])
        self.field_steps[key] = step
        step_entry = ttk.Entry(caption, textvariable=step, width=7, justify="right")
        step_entry.pack(side="right")
        step_entry.bind("<FocusIn>", lambda event: self.status.set("步进决定每次 − / + 改变多少；先填正数，再点按钮。整数参数使用整数步进。"))
        self.step_entries[key] = step_entry
        ttk.Label(caption, text="步进", style="Muted.TLabel").pack(side="right", padx=(3, 4))
        editor = ttk.Frame(frame, style="Card.TFrame")
        editor.pack(fill="x")
        var = tk.StringVar()
        self.variables[key] = var
        minus = ttk.Button(editor, text="−", width=2, command=lambda: self.adjust_field(key, -1))
        minus.pack(side="left")
        plus = ttk.Button(editor, text="+", width=2, command=lambda: self.adjust_field(key, 1))
        plus.pack(side="right")
        self.field_adjusters[key] = (minus, plus)
        entry = ttk.Entry(editor, textvariable=var, width=11, justify="right")
        self.entries[key] = entry
        entry.pack(side="left", fill="x", expand=True, padx=5)
        entry.bind("<KeyRelease>", lambda e: self.schedule())
        entry.bind("<Return>", lambda e: self.run(background=True))
        entry.bind("<Up>", lambda e: self.step_key(key, 1))
        entry.bind("<Down>", lambda e: self.step_key(key, -1))

    def step_key(self, key, direction):
        self.adjust_field(key, direction)
        return "break"

    def adjust_field(self, key, direction):
        if str(self.entries[key].cget("state")) == "disabled":
            return False
        try:
            lower, upper = FIELD_BOUNDS[key]
            value = adjust_numeric_text(self.variables[key].get(), self.field_steps[key].get(), direction,
                                        minimum=lower, maximum=upper, integer=key == "horizon")
        except ValueError as exc:
            self.status.set(str(exc))
            return False
        self.variables[key].set(value)
        self.schedule()
        return True

    @staticmethod
    def clean_step_preferences(data):
        if not isinstance(data, dict):
            raise ValueError("步进设置应为 JSON 对象。")
        cleaned = {"control": {}, "signal": {}}
        controls, signals = data.get("control", {}), data.get("signal", {})
        if not isinstance(controls, dict) or not isinstance(signals, dict):
            raise ValueError("步进设置格式无效。")
        for key, value in controls.items():
            if key not in FIELD_STEPS:
                continue
            try:
                validate_numeric_step(value, integer=key == "horizon")
                cleaned["control"][key] = str(value)
            except ValueError:
                continue
        for algorithm, values in signals.items():
            if algorithm not in PARAMETERS or not isinstance(values, dict):
                continue
            for key, value in values.items():
                if key not in {spec[0] for spec in PARAMETERS[algorithm]}:
                    continue
                try:
                    validate_numeric_step(value, integer=key in ("window", "polyorder", "degree"),
                                          odd=key == "window" and algorithm in ("median", "savgol"))
                    cleaned["signal"].setdefault(algorithm, {})[key] = str(value)
                except ValueError:
                    continue
        return cleaned

    def load_step_preferences(self, path=None):
        path = Path(path) if path is not None else data_dir() / "adjustment_steps.json"
        if not path.exists():
            return False
        try:
            settings = self.clean_step_preferences(json.loads(path.read_text(encoding="utf-8-sig")))
        except (OSError, ValueError, TypeError):
            self.status.set("步进设置无法读取，已保留默认设置。")
            return False
        for key, value in settings["control"].items():
            self.field_steps[key].set(value)
        self.signal_lab._step_cache.update(settings["signal"])
        for key, value in settings["signal"].get(self.signal_lab.key(), {}).items():
            self.signal_lab.step_values[key].set(value)
        return True

    def save_step_preferences(self, path=None):
        path = Path(path) if path is not None else data_dir() / "adjustment_steps.json"
        settings = self.clean_step_preferences({"control": {key: var.get() for key, var in self.field_steps.items()},
                                                "signal": self.signal_lab._step_cache})
        path.parent.mkdir(exist_ok=True)
        temporary = path.with_name(path.name + ".tmp")
        temporary.write_text(json.dumps(settings, ensure_ascii=False, indent=2), encoding="utf-8")
        temporary.replace(path)

    def build_usage(self):
        page = self.pages["help"]
        intro = ttk.Frame(page, style="Panel.TFrame", padding=16)
        intro.pack(fill="x", pady=(0, 14))
        ttk.Label(intro, text="边操作，边理解结果", style="Card.TLabel", font=(FONT, 14, "bold")).pack(anchor="w")
        ttk.Label(intro, text="下方卡片会显示当前缺哪一步。点击按钮可直接进入对应操作；按 F1 随时查看当前页用法。",
                  style="Muted.TLabel", wraplength=1040).pack(anchor="w", pady=(6, 10))
        actions = ttk.Frame(intro, style="Card.TFrame")
        actions.pack(fill="x")
        ttk.Button(actions, text="跑一遍数据到调参示例", command=self.run_guided_example, style="Accent.TButton").pack(side="left")
        ttk.Button(actions, text="导入自己的记录", command=lambda: self.guide_action("import_data")).pack(side="left", padx=8)
        ttk.Button(actions, text="使用串口采集", command=lambda: self.show_page("debug")).pack(side="left")
        self.usage_guide = GuidancePanel(page, COLORS, FONT, self.guide_action, compact=False)
        self.usage_guide.pack(fill="x", pady=(0, 14))
        self.usage_guide.overview("overview")
        shortcuts = ttk.Frame(page, style="Panel.TFrame", padding=16)
        shortcuts.pack(fill="x")
        ttk.Label(shortcuts, text="参数调节与调试入口", style="Card.TLabel", font=(FONT, 12, "bold")).pack(anchor="w")
        ttk.Label(shortcuts, text="滑块用于找大致范围，− / + 按你设置的步进精调。Q / R 的步进按实际系数相加减；奇数窗口用 2、4 等偶数步进。",
                  style="Muted.TLabel", wraplength=1040).pack(anchor="w", pady=(6, 12))
        tools = ttk.Frame(shortcuts, style="Card.TFrame")
        tools.pack(fill="x")
        for title, action in (("去调数据处理系数", "back_data"), ("从模型推荐控制参数", "open_auto_tuning"),
                              ("查看传输协议", "show_protocol"), ("运行算法自检", "show_audit")):
            ttk.Button(tools, text=title, command=lambda key=action: self.guide_action(key)).pack(side="left", padx=(0, 8))
        health_button = ttk.Menubutton(tools, text="调试体检")
        health_button.pack(side="left")
        health_menu = tk.Menu(health_button, tearoff=False)
        for label, action in (("采样与时序", self.open_capture_health), ("频域与极点", self.open_frequency),
                              ("实测诊断与下一轮实验", self.open_review_health)):
            health_menu.add_command(label=label, command=action)
        health_button.configure(menu=health_menu)

    def usage_context(self):
        page = getattr(self, "_usage_page", "signal")
        if hasattr(self, "usage_guide"):
            page = self.usage_guide.TOPICS.get(self.usage_guide.topic.get()) or page
        lab, panel, debug = self.signal_lab, self.identification, self.debug_panel
        data = panel.dataset if page == "data" else lab.dataset
        try:
            trace_current = self.trace is not None and asdict(self.get_config()) == asdict(self.last_config)
        except (ValueError, TypeError, tk.TclError):
            trace_current = False
        source_signature = None
        if panel.result is not None:
            result = panel.result
            selected = result.stats.get("model_kind", "first")
            shape = (result.wn, result.zeta) if selected == "second" else () if selected == "double" else (result.tau,)
            source_signature = (selected, result.gain, *shape, result.delay, result.stats.get("dt"))
        return {"data_loaded": data is not None, "has_input": data is not None and data.get("u") is not None,
                "signal_algorithm": lab.key(),
                "identification_method": next((key for key, label in panel.METHODS.items() if label == panel.method.get()), "auto"),
                "controller": next((key for key, label in CONTROLLERS.items() if label == self.variables["controller"].get()), "pid"),
                "processed_ok": lab.result is not None, "id_fitted": panel.result is not None,
                "id_transferable": bool(panel.result and panel.result.transferable),
                "has_trace": trace_current, "baseline_pinned": self.baseline is not None,
                "model_ready": trace_current,
                "review_loaded": self.review_panel.record is not None,
                "device_config_registered": self.review_panel.deployed_config is not None,
                "device_config_confirmed": self.review_panel.confirmed.get(),
                "review_compared": self.review_panel.result is not None,
                "id_transfer_applied": bool(trace_current and self._identified_signature is not None and
                                             self._identified_signature == source_signature),
                "device_connected": bool(debug.receiver and debug.receiver.status in ("connected", "connecting")),
                "samples": len(debug.rows) if page == "debug" else len(data["t"]) if data is not None else 0}

    def poll_usage(self):
        if self._closed:
            return
        self.usage_guide.update_context(getattr(self, "_usage_page", "signal"), self.usage_context())
        self._usage_poll_id = self.after(350, self.poll_usage)

    def show_usage(self):
        page = getattr(self, "_usage_page", "signal")
        self.usage_guide.overview(page)
        self.usage_guide.update_context(page, self.usage_context())
        self.show_page("help")

    def guide_action(self, action):
        if action == "show_frequency":
            return self.open_frequency()
        if action == "show_sampling_health":
            return self.open_capture_health()
        if action == "show_diagnosis":
            return self.open_review_health()
        if action == "run_guided_example":
            return self.run_guided_example()
        if action in ("import_data", "back_data", "apply_data", "send_identification"):
            self.show_page("signal")
            if action == "import_data":
                return self.signal_lab.import_data()
            if action == "apply_data":
                return self.signal_lab.apply()
            if action == "send_identification":
                return self.signal_lab.send_to_identification()
        elif action in ("load_id_demo", "fit_model", "transfer_model"):
            self.show_page("data")
            if action == "load_id_demo":
                return self.identification.load_demo()
            if action == "fit_model":
                return self.identification.fit(background=True)
            return self.identification.transfer()
        elif action == "open_auto_tuning":
            return self.open_auto_tuning()
        elif action in ("open_review", "register_deployed", "compare_recording"):
            self.show_page("review")
            if action == "register_deployed":
                return self.register_deployed_config()
            if action == "compare_recording":
                if self.review_panel.record is not None or self.review_panel.use_current_recording():
                    return self.review_panel.start("compare")
        elif action in ("run_control", "pin_baseline"):
            self.show_page("sim")
            self.control_tabs.select(self.manual_page)
            return self.run(background=True) if action == "run_control" else self.pin_baseline()
        elif action in ("open_devices", "start_demo_capture", "send_capture", "show_protocol", "show_audit"):
            self.show_page("debug")
            if action == "start_demo_capture":
                return self.debug_panel.start_demo()
            if action == "send_capture":
                return self.debug_panel.publish(navigate=True)
            if action == "show_protocol":
                self.debug_panel.notebook.select(2)
            if action == "show_audit":
                self.debug_panel.notebook.select(3)
                self.debug_panel.run_audit()

    def run_guided_example(self):
        self.identification.load_demo()
        self.identification.method.set(self.identification.METHODS["arx"])
        data = self.identification.dataset
        self.signal_lab.set_data(data["t"], data["signal"], name="操作示例：开环输入与输出", u=data["u"], r=data.get("r"))
        if self.identification.fit(background=False):
            self.open_auto_tuning(start=True)
            self.status.set("示例已完成数据处理和 ARX 辨识；正在推荐参数。可比较曲线，再采用或撤销。")
            return True
        self.show_page("data")
        return False

    def tuning_source(self):
        panel = getattr(self, "identification", None)
        return {"result": None if panel is None else panel.result,
                "name": "" if panel is None or panel.dataset is None else panel.dataset.get("name", "采样记录"),
                "processed": False if panel is None else panel.processed.get()}

    def open_auto_tuning(self, start=False):
        self.show_page("sim")
        self.control_tabs.select(self.tuning_page)
        self.tuning_panel.refresh_source()
        if start:
            return self.tuning_panel.start()
        return True

    def adopt_tuning(self, result, source):
        if source.get("result") is not self.identification.result:
            self.status.set("辨识模型已变更，请重新推荐参数。")
            return False
        self._tuning_undo = {"config": copy.deepcopy(self.get_config()), "context": self.model_context,
                             "signature": self._identified_signature, "baseline": self.baseline, "offset": self._model_offset}
        self.cancel_simulation()
        self.set_config(copy.deepcopy(result.config))
        offset = source["result"].offset
        self.model_context = f"推荐参数 / 零输入输出偏置 {offset:.6g}；Δy = y − {offset:.6g}。仅采用到本地仿真。"
        self._model_offset = offset
        self._identified_signature = model_signature(result.config)
        self.baseline = None if result.baseline is None else (copy.deepcopy(result.baseline), "采用前 PID 参数")
        self.apply_simulation(result.config, copy.deepcopy(result.recommended))
        self.control_tabs.select(self.manual_page)
        self.show_page("sim")
        return True

    def undo_tuning(self):
        if self._tuning_undo is None:
            return False
        previous, self._tuning_undo = self._tuning_undo, None
        self.cancel_simulation()
        self.set_config(previous["config"])
        self.model_context, self._identified_signature = previous["context"], previous["signature"]
        self._model_offset = previous.get("offset", 0.0)
        self.baseline = previous["baseline"]
        self.run(background=True)
        self.control_tabs.select(self.manual_page)
        self.show_page("sim")
        return True

    def combo(self, parent, key, label, choices):
        ttk.Label(parent, text=label, style="Card.TLabel").pack(anchor="w", pady=(7, 4))
        var = tk.StringVar()
        self.variables[key] = var
        box = ttk.Combobox(parent, values=list(choices.values()), textvariable=var, state="readonly")
        box.pack(fill="x", pady=(0, 5))
        box.bind("<<ComboboxSelected>>", lambda e: self.selection_changed(key))
        self.combos[key] = box
        return box

    def build_simulation(self):
        page = self.pages["sim"]
        bar = ttk.Frame(page)
        bar.pack(fill="x", pady=(0, 12))
        self.preset = tk.StringVar(value=next(iter(PRESETS)))
        ttk.Label(bar,text="实验方案",font=(FONT,9),foreground=COLORS["muted"]).pack(side="left",padx=(0,10))
        ttk.Combobox(bar, values=list(PRESETS), textvariable=self.preset, state="readonly", width=32).pack(side="left")
        ttk.Button(bar, text="应用示例", command=self.apply_preset).pack(side="left", padx=8)
        parameter_button = ttk.Menubutton(bar, text="控制参数")
        parameter_button.pack(side="left")
        parameter_menu = tk.Menu(parameter_button, tearoff=False)
        parameter_menu.add_command(label="载入控制参数", command=self.load_config)
        parameter_menu.add_command(label="保存控制参数", command=self.save_config)
        parameter_button.configure(menu=parameter_menu)
        self.parameter_menu = parameter_menu
        ttk.Button(bar, text="登记实机参数 → 复盘", command=self.register_deployed_config).pack(side="right")
        self.control_tabs = CachedNotebook(page)
        self.control_tabs.pack(fill="both", expand=True)
        self.manual_page, self.tuning_page = ttk.Frame(self.control_tabs), ttk.Frame(self.control_tabs)
        self.control_tabs.add(self.manual_page, text="手动调试与对照")
        self.control_tabs.add(self.tuning_page, text="从数据自动推荐参数")
        content = ttk.Frame(self.manual_page)
        content.pack(fill="both", expand=True)
        left = ttk.Frame(content, style="Panel.TFrame", width=308)
        left.pack(side="left", fill="y", padx=(0, 16))
        left.pack_propagate(False)
        scroll = ScrollPanel(left)
        scroll.pack(fill="both", expand=True)
        settings = scroll.inner
        self.section(settings, "对象模型")
        self.combo(settings, "model", "连续时间模型", MODELS)
        self.formula = ttk.Label(settings, text="", style="Muted.TLabel", wraplength=250)
        self.formula.pack(anchor="w", pady=(3, 8))
        for key, label in (("gain", "对象增益 K"), ("tau", "时间常数 τ / s"), ("wn", "自然频率 ωn / rad·s⁻¹"), ("zeta", "阻尼比 ζ")):
            self.field(settings, key, label)
        self.section(settings, "控制器")
        self.combo(settings, "controller", "控制方法", CONTROLLERS)
        self.controller_help = ttk.Label(settings, text="", style="Muted.TLabel", wraplength=250)
        self.controller_help.pack(anchor="w", pady=(4, 8))
        self.weight_panel = ttk.Frame(settings, style="Card.TFrame")
        self.weight_panel.pack(fill="x")
        for key, label in (("qy", "输出偏差权重 Qy"), ("qv", "变化率权重 Qv"), ("effort", "输入代价 R"),
                           ("horizon", "预测步数 N"), ("smoothness", "指令变化代价 Δu")):
            self.field(self.weight_panel, key, label)
        # 速度估计只属于 LQR / MPC；PID 与串级时整个面板隐藏。
        self.observer_panel = ttk.Frame(settings, style="Card.TFrame")
        self.observer_box = self.combo(self.observer_panel, "observer", "速度估计", OBSERVERS)
        self.field(self.observer_panel, "observer_pole_factor", "观测器极点倍数")
        self.field(self.observer_panel, "observer_q", "Kalman Q / 过程方差")
        self.field(self.observer_panel, "observer_r", "Kalman R / 测量方差")
        self.observer_help = ttk.Label(
            self.observer_panel,
            text="速度估计：观测器只读取测量输出 y 与控制量 u，不弥补未建模动态；"
                 "Kalman 的 Q/R 是噪声方差，需按实测噪声标定。默认“理想速度”只用于仿真对照。",
            style="Muted.TLabel", wraplength=250)
        self.observer_help.pack(anchor="w", pady=(4, 8))
        self.observer_panel.pack_forget()
        self.pid_panel = ttk.Frame(settings, style="Card.TFrame")
        self.pid_panel.pack(fill="x")
        for key, label in (("kp", "比例 Kp"), ("ki", "积分 Ki / s⁻¹"), ("kd", "微分 Kd / s"), ("tf", "微分滤波 Tf / s"),
                           ("b", "P 通路设定值权重 b"), ("c", "D 通路设定值权重 c"),
                           ("integral_separation", "积分分离阈值 ε")):
            self.field(self.pid_panel, key, label)
        self.field(settings, "limit", "输出限幅 ±U")
        self.pid_options = ttk.Frame(settings, style="Card.TFrame")
        self.pid_options.pack(fill="x")
        for key, label in (("antiwindup", "条件积分抗饱和"), ("cascade", "启用位置／速度串级")):
            self.variables[key] = tk.BooleanVar()
            ttk.Checkbutton(self.pid_options, text=label, variable=self.variables[key], command=self.cascade_changed if key == "cascade" else self.schedule).pack(anchor="w", pady=5)
        self.inner_panel = ttk.Frame(settings, style="Card.TFrame")
        self.inner_panel.pack(fill="x")
        for key, label in (("inner_kp", "内环 Kp"), ("inner_ki", "内环 Ki / s⁻¹"), ("rate_limit", "外环限幅 ±速度")):
            self.field(self.inner_panel, key, label)
        self.section(settings, "实验条件")
        self.combo(settings, "signal", "目标信号", SIGNALS)
        for key, label in (("target", "目标幅值"), ("frequency", "信号频率 / Hz"), ("dt", "采样周期 Ts / s"),
                           ("duration", "实验时长 / s"), ("delay", "执行时延 / s"), ("noise", "测量噪声 σ"),
                           ("disturbance", "对象输入扰动"), ("disturb_at", "扰动时刻 / s")):
            self.field(settings, key, label)
        self.section(settings, "测量反馈链")
        self.field(settings, "measurement_tf", "完整测量低通 τ / s（0旁路）")
        self.field(settings, "measurement_quantum", "测量量化步长（0关闭）")
        ttk.Label(settings, text="完整测量滤波会改变反馈延迟与稳定裕度；与仅作用于微分支路的 Tf 不同。", style="Muted.TLabel", wraplength=250).pack(fill="x")
        ttk.Checkbutton(settings, text="参数修改后自动计算", variable=self.auto).pack(anchor="w", pady=(16, 8))
        ttk.Label(settings, text="量纲采用归一化单位；噪声种子固定，便于比较。", style="Muted.TLabel", wraplength=250).pack(anchor="w", pady=(0, 14))
        ttk.Button(left, text="运行仿真   Ctrl + Enter", style="Accent.TButton", command=lambda: self.run(background=True)).pack(fill="x", padx=15, pady=(10, 5))
        ttk.Button(left, text="取消计算", command=self.cancel_simulation).pack(fill="x", padx=15, pady=(0, 10))
        right = ttk.Frame(content)
        right.pack(side="left", fill="both", expand=True)
        self.metric_values = []
        cards = ttk.Frame(right)
        right.columnconfigure(0,weight=1)
        right.rowconfigure(1,weight=3,minsize=115)
        right.rowconfigure(2,weight=2,minsize=100)
        cards.grid(row=0,column=0,sticky="ew",pady=(0,12))
        for i, title in enumerate(("超调量", "上升时间 10–90%", "调节时间 ±2%", "末段平均误差")):
            card = ttk.Frame(cards, style="Panel.TFrame", padding=(14, 12))
            card.grid(row=0, column=i, sticky="nsew", padx=(0, 8 if i < 3 else 0))
            cards.columnconfigure(i, weight=1, uniform="metric")
            name = ttk.Label(card, text=title, style="Muted.TLabel", font=(FONT, 9))
            name.pack(anchor="w")
            value = ttk.Label(card, text="—", style="Value.TLabel",font=(MONO,23,"bold"))
            value.metric_font = tkfont.Font(self, family=MONO, size=23, weight="bold")
            value.configure(font=value.metric_font)
            value.pack(anchor="w", pady=(8, 0))
            card.bind("<Configure>", lambda event, v=value, n=name: self.fit_metric(v, n))
            self.metric_values.append((name, value))
        self.response_plot = Plot(right, "目标与输出", "归一化输出", height=330)
        self.response_plot.grid(row=1,column=0,sticky="nsew",pady=(0,12))
        self.control_plot = Plot(right, "控制量", "归一化输入", height=200)
        self.control_plot.grid(row=2,column=0,sticky="nsew")
        tools = ttk.Frame(right)
        tools.grid(row=3,column=0,sticky="ew",pady=(12,0))
        self.simulation_tools=tools
        for label, action in (("设为对照", self.pin_baseline), ("清除对照", self.clear_baseline)):
            button = ttk.Button(tools, text=label, command=action)
            button.pack(side="left", padx=(0, 7))
        export = ttk.Menubutton(tools, text="导出 ▾")
        export.pack(side="left", padx=(0, 7))
        menu = tk.Menu(export, tearoff=False)
        for label, action in (("导出 CSV", self.export_csv), ("导出图 SVG", self.export_svg),
                              ("导出报告", self.export_report), ("导出 C 控制器", self.export_controller)):
            menu.add_command(label=label, command=action)
        export.configure(menu=menu)
        self.export_menu = menu
        self.summary = ttk.Label(right, text="", foreground=COLORS["muted"], wraplength=850, font=(FONT, 9))
        self.summary.grid(row=4,column=0,sticky="ew",pady=(10,0))
        right.bind("<Configure>", lambda event: self.summary.configure(wraplength=max(300, event.width-10)))
        self.tuning_panel = TuningPanel(self.tuning_page, Plot, COLORS, FONT, self.status,
                                        self.tuning_source, self.get_config, self.adopt_tuning, self.undo_tuning,
                                        lambda: self.show_page("data"))
        self.tuning_panel.pack(fill="both", expand=True)
        self.frequency_page = ttk.Frame(self.control_tabs)
        self.control_tabs.add(self.frequency_page, text="频域体检与极点")
        self.frequency_panel = FrequencyPanel(self.frequency_page, Plot, COLORS, FONT, self.status,
                                              self.get_config, self.open_time_domain)
        self.frequency_panel.pack(fill="both", expand=True)
        self.design_page = ttk.Frame(self.control_tabs)
        self.control_tabs.add(self.design_page, text="经典设计与模型复验")
        self.design_panel = ControlDesignPanel(self.design_page, Plot, COLORS, FONT, self.get_config, self.adopt_robust_candidate)
        self.design_panel.pack(fill="both", expand=True)
        self.deployment_page = ttk.Frame(self.control_tabs)
        self.control_tabs.add(self.deployment_page, text="参数下发与回读")
        self.deployment_panel = DeploymentPanel(self.deployment_page, COLORS, FONT, self.get_config,
                                                on_verified=self.deployment_verified,
                                                is_capture_active=lambda: bool(self.debug_panel.receiver and self.debug_panel.receiver.status in ("connecting", "connected")))
        self.deployment_panel.pack(fill="both", expand=True)

    def adopt_robust_candidate(self, config):
        self.set_config(config)
        self.control_tabs.select(self.manual_page)
        self.status.set("已采用有限角点下的局部 PID 候选，正在重新仿真；设备参数未修改。")
        self.run(background=True)

    def deployment_verified(self, result):
        config = result.config
        offset = self._model_offset if self._identified_signature == model_signature(config) else 0.
        self.review_panel.register_config(config, offset, confirmed=True)
        self.review_panel.note.set(f"CP1 版本 {result.revision} 已在 {result.port} 应答并回读匹配；已登记发送时参数，下一步采集真实响应复验。")
        self.status.set(f"设备参数版本 {result.revision} 已回读确认并登记到实测复盘。")

    def open_time_domain(self):
        self.show_page("sim")
        self.control_tabs.select(self.manual_page)

    def open_frequency(self):
        self.show_page("sim")
        self.control_tabs.select(self.frequency_page)

    def build_health_panels(self):
        self.capture_health_page = ttk.Frame(self.debug_panel.notebook)
        self.debug_panel.notebook.add(self.capture_health_page, text="采样与时序体检")
        self.capture_health = HealthPanel(self.capture_health_page, Plot, COLORS, FONT, self.status,
            {"当前采集记录": self.capture_health_source, "当前导入记录": self.imported_health_source,
             "导入前原始映射": lambda: self.health_source(self._raw_import_health_record, self.health_config())}, self.get_config,
            lambda: self.open_capture(), self.open_time_domain, self.open_frequency)
        self.capture_health.pack(fill="both", expand=True)
        self.debug_panel.health_tab = self.capture_health_page
        self.debug_panel.notebook.bind("<<NotebookTabChanged>>", self.toggle_debug_intake, add="+")
        self.review_health_page = ttk.Frame(self.review_panel.notebook)
        self.review_panel.notebook.add(self.review_health_page, text="体检与诊断")
        self.review_health = HealthPanel(self.review_health_page, Plot, COLORS, FONT, self.status,
            {"本轮复盘记录": self.review_health_source}, lambda: self.review_panel.deployed_config,
            lambda: self.open_capture(), lambda: self.review_panel.notebook.select(0), self.open_frequency, diagnostics=True)
        self.review_health.pack(fill="both", expand=True)
        self.review_panel.health_panel = self.review_health
        self.review_panel.health_tab = self.review_health_page

    def open_capture(self):
        self.show_page("debug")
        self.debug_panel.notebook.select(0)

    def toggle_debug_intake(self, event=None):
        """Health already exposes capture/control actions; keep its chart usable."""
        compact = self.debug_panel.notebook.select() == str(self.capture_health_page)
        if compact == getattr(self, "_debug_intake_compact", None):
            return
        if compact:
            self.debug_intake.pack_forget()
        elif not self.debug_intake.winfo_manager():
            self.debug_intake.pack(fill="x", pady=(0, 8), before=self.debug_panel)
        self._debug_intake_compact = compact

    def open_capture_health(self):
        self.show_page("debug")
        self.debug_panel.notebook.select(self.capture_health_page)

    def open_review_health(self):
        self.show_page("review")
        self.review_panel.notebook.select(self.review_health_page)

    def matching_frequency(self, config):
        panel = self.frequency_panel
        if panel.result is None or panel.analyzed_config is None or config is None:
            return None
        return panel.result if asdict(config) == asdict(panel.analyzed_config) else None

    def health_source(self, dataset, config):
        if dataset is None:
            return None
        data = {"t": dataset["t"], "y": dataset.get("y", dataset.get("signal")),
                "u": dataset.get("u"), "r": dataset.get("r"),
                "name": dataset.get("name", (dataset.get("source") or {}).get("name", "采样记录"))}
        for key in ("seq", "transport_stats"):
            if dataset.get(key) is not None:
                data[key] = dataset[key]
        if data.get("transport_stats") is None and (dataset.get("source") or {}).get("transport_stats") is not None:
            data["transport_stats"] = dataset["source"]["transport_stats"]
        frequency = self.matching_frequency(config)
        if frequency is not None:
            data["frequency"] = {"stats": copy.deepcopy(frequency.stats), "method": frequency.method,
                                 "warnings": list(frequency.warnings)}
            data["bandwidth_hz"] = frequency.stats.get("bandwidth_hz")
        return data

    def capture_health_source(self):
        try:
            config = self.get_config()
        except (ValueError, TypeError):
            config = None
        return self.health_source(self.debug_panel.recording(), config)

    def imported_health_source(self):
        try:
            config = self.get_config()
        except (ValueError, TypeError):
            config = None
        return self.health_source(self.signal_lab.dataset, config)

    def health_config(self):
        try:
            return self.get_config()
        except (ValueError, TypeError):
            return None

    def inspect_import_mapping(self, data):
        self._raw_import_health_record = copy.deepcopy(data)
        self.open_capture_health()
        self.capture_health.source.set("导入前原始映射")
        return self.capture_health.start()

    def review_health_source(self):
        return self.health_source(self.review_panel.record, self.review_panel.deployed_config)

    def fit_metric(self, value, name):
        width = max(50, value.master.winfo_width() - 30)
        font = value.metric_font
        for size in range(23, 10, -1):
            font.configure(size=size)
            if font.measure(value.cget("text")) <= width:
                break
        name.configure(wraplength=width)

    def cascade_changed(self):
        if self.variables["cascade"].get():
            self.variables["model"].set(MODELS["position"])
            self.variables["controller"].set(CONTROLLERS["pid"])
        self.update_fields()
        self.schedule()

    def selection_changed(self, key):
        if key == "controller" and self.variables["controller"].get() != CONTROLLERS["pid"]:
            self.variables["cascade"].set(False)
        if key == "model" and self.variables["model"].get() != MODELS["position"]:
            self.variables["cascade"].set(False)
        if key == "observer":
            self.status.set("速度估计仅用于 LQR / MPC；PID / 串级会忽略。观测器只使用 y/u，Q/R 需按实测噪声标定。")
        self.update_fields()
        self.schedule()

    def update_fields(self):
        model = self.variables["model"].get()
        method = self.variables["controller"].get()
        is_pid, is_mpc = method == CONTROLLERS["pid"], method == CONTROLLERS["mpc"]
        enabled = {"tau": model in (MODELS["first"], MODELS["position"]),
                   "wn": model == MODELS["second"], "zeta": model == MODELS["second"],
                   "frequency": self.variables["signal"].get() != SIGNALS["step"]}
        for name in ("inner_kp", "inner_ki", "rate_limit"):
            enabled[name] = is_pid and self.variables["cascade"].get()
        for name in ("kp", "ki", "kd", "tf", "b", "c", "integral_separation"):
            enabled[name] = is_pid
        enabled.update({"qy": not is_pid, "qv": not is_pid and model != MODELS["first"],
                        "effort": not is_pid, "horizon": is_mpc, "smoothness": is_mpc})
        observer_kind = self.variables["observer"].get()
        enabled.update({"observer_pole_factor": not is_pid and observer_kind == OBSERVERS["luenberger"],
                        "observer_q": not is_pid and observer_kind == OBSERVERS["kalman"],
                        "observer_r": not is_pid and observer_kind == OBSERVERS["kalman"]})
        for key, active in enabled.items():
            self.entries[key].configure(state="normal" if active else "disabled")
            self.step_entries[key].configure(state="normal" if active else "disabled")
            for button in self.field_adjusters[key]:
                button.configure(state="normal" if active else "disabled")
            self.field_labels[key].configure(foreground=COLORS["ink"] if active else COLORS["disabled"])
        self.weight_panel.pack_forget()
        self.observer_panel.pack_forget()
        self.pid_panel.pack_forget()
        self.pid_options.pack_forget()
        self.inner_panel.pack_forget()
        if not is_pid:
            # 高级方法的权重放在方法选择下方，免去查找不相关 PID 参数。
            self.weight_panel.pack(fill="x", after=self.controller_help)
            self.observer_panel.pack(fill="x", after=self.weight_panel)
        else:
            self.pid_panel.pack(fill="x", after=self.controller_help)
            self.pid_options.pack(fill="x", after=self.field_frames["limit"])
            if self.variables["cascade"].get():
                self.inner_panel.pack(fill="x", after=self.pid_options)
        pid_help = "按偏差调节 P、I、D；b/c 为设定值权重（c=0 对测量值微分，c>0 可产生微分冲击），ε 为积分分离阈值。"
        if self.variables["cascade"].get():
            pid_help = "串级模式：外环使用 P/I/D 与 b/c/ε（限幅 ±速度），内环保持 PI 调节速度。"
        if observer_kind != OBSERVERS["off"]:
            pid_help += " 速度估计仅用于 LQR / MPC，当前 PID / 串级会忽略该设置。"
        descriptions = {
            CONTROLLERS["pid"]: pid_help,
            CONTROLLERS["lqr"]: "Qy 大：更重视输出误差；R 大：更节省控制量。二阶模型默认使用理想速度反馈；"
                                "可在下方“速度估计”选择 Luenberger / Kalman，它们只吃 y/u。",
            CONTROLLERS["mpc"]: "每一步预测并重新优化。N 是向前看的步数；Δu 权重大：指令变化更平滑。"
                                "二阶模型可在下方选择用观测器估计速度。",
        }
        self.controller_help.configure(text=descriptions.get(method, ""))
        if hasattr(self, "export_menu"):
            self.export_menu.entryconfigure("导出 C 控制器", state="normal" if is_pid else "disabled")

    def set_config(self, config):
        for name, preset in PRESETS.items():
            if asdict(preset) == asdict(config):
                self.preset.set(name)
                break
        for key, value in asdict(config).items():
            if key == "model":
                value = MODELS[value]
            elif key == "signal":
                value = SIGNALS[value]
            elif key == "controller":
                value = CONTROLLERS[value]
            elif key == "observer":
                value = OBSERVERS[value]
            elif isinstance(value, (float, int)) and not isinstance(value, bool):
                value = str(value)
            self.variables[key].set(value)
        self.update_fields()

    def get_config(self):
        data = {}
        for key, var in self.variables.items():
            val = var.get()
            if key in ("model", "signal", "controller", "observer"):
                options = {"model": MODELS, "signal": SIGNALS, "controller": CONTROLLERS,
                           "observer": OBSERVERS}[key]
                try:
                    val = next(k for k, v in options.items() if v == val)
                except StopIteration:
                    raise ValueError("请选择有效模型、信号、控制器和速度估计。") from None
            elif key not in ("antiwindup", "cascade"):
                try:
                    val = float(val)
                except ValueError:
                    raise ValueError(f"请为 {key} 输入数值。") from None
            data[key] = val
        return Config.from_dict(data)

    def schedule(self):
        if self.pending:
            self.after_cancel(self.pending)
            self.pending = None
        if self.auto.get():
            self.pending = self.after(650, lambda: self.run(quiet=True, background=True))

    def run(self, quiet=False, background=False):
        if self.pending:
            self.after_cancel(self.pending)
            self.pending = None
        try:
            config = self.get_config()
        except (ValueError, OverflowError) as exc:
            self.status.set(str(exc))
            if not quiet:
                messagebox.showerror("请检查参数", str(exc), parent=self)
            return False
        self._sim_generation += 1
        generation = self._sim_generation
        if self._sim_cancel:
            self._sim_cancel.set()
        if background:
            request = (generation, config, quiet)
            if self._sim_thread is not None:
                self._sim_waiting = request
            else:
                self.start_simulation(request)
            return True
        self._sim_waiting = None
        try:
            trace = simulate(config)
        except (ValueError, OverflowError) as exc:
            self.status.set(str(exc))
            if not quiet:
                messagebox.showerror("请检查参数", str(exc), parent=self)
            return False
        self.apply_simulation(config, trace)
        return True

    def start_simulation(self, request):
        generation, config, quiet = request
        cancel = self._sim_cancel = threading.Event()
        self.status.set("正在计算 " + CONTROLLERS[config.controller] + "…")
        def work():
            try:
                result = simulate(config, cancel_event=cancel)
                self._sim_results.put((generation, config, result, None, quiet))
            except SimulationCancelled:
                self._sim_results.put((generation, config, None, None, quiet))
            except Exception as exc:
                self._sim_results.put((generation, config, None, str(exc), quiet))
        self._sim_thread = threading.Thread(target=work, daemon=True)
        self._sim_thread.start()

    def poll_simulation(self):
        if self._closed:
            return
        try:
            while True:
                generation, config, trace, error, quiet = self._sim_results.get_nowait()
                self._sim_thread = None
                if generation == self._sim_generation:
                    if error:
                        self.status.set("计算失败：" + error)
                        if not quiet:
                            messagebox.showerror("计算失败", error, parent=self)
                    elif trace is not None:
                        self.apply_simulation(config, trace)
                if self._sim_waiting is not None:
                    request, self._sim_waiting = self._sim_waiting, None
                    self.start_simulation(request)
        except queue.Empty:
            pass
        self._sim_poll_id = self.after(80, self.poll_simulation)

    def cancel_simulation(self):
        if self.pending:
            self.after_cancel(self.pending)
            self.pending = None
        self._sim_generation += 1
        self._sim_waiting = None
        if self._sim_cancel:
            self._sim_cancel.set()
        self.status.set("已取消计算；保留上一次完成的结果。")

    def ensure_trace(self):
        try:
            config = self.get_config()
        except ValueError as exc:
            self.status.set(str(exc))
            return False
        if self.trace is None or asdict(config) != asdict(self.last_config):
            self.run(background=True)
            self.status.set("参数已修改，正在重新计算；完成后可导出或固定对照。")
            return False
        return True

    def apply_simulation(self, config, trace):
        signature = model_signature(config)
        if self._identified_signature is not None and signature != self._identified_signature:
            self.model_context = ""
            self._identified_signature = None
            self._model_offset = 0.0
        self.last_config, self.trace = config, trace
        formulas = {"first": "G(s) = K / (τs + 1)", "second": "G(s) = Kωn² / (s² + 2ζωns + ωn²)",
                    "position": "G(s) = K / [s(τs + 1)]", "double": "G(s) = K / s²"}
        self.formula.configure(text=formulas[config.model])
        self.draw_simulation()
        m = metrics(trace, config.limit)
        if config.signal == "step" and abs(config.target) > 1e-9:
            pairs = [("超调量", m["overshoot"], "%"), ("上升时间 10–90%", m["rise"], "s"),
                     ("调节时间 ±2%", m["settling"], "s"), ("末段平均误差", m["tail_error"], "")]
        else:
            pairs = [("跟踪 RMSE", m["rmse"], ""), ("绝对误差积分 IAE", m["iae"], ""),
                     ("控制量峰值", m["peak_u"], ""), ("输出饱和占比", m["saturation"], "%")]
        for (name, value), (label, number, unit) in zip(self.metric_values, pairs):
            name.configure(text=label)
            value.configure(text="—" if number is None else f"{number:.3g}{(' ' + unit) if unit else ''}")
            self.fit_metric(value, name)
        self.summary.configure(text=f"RMSE {m['rmse']:.4g}    ·    IAE {m['iae']:.4g}    ·    饱和采样 {m['saturation']:.1f}%    ·    {len(trace.t):,} 点\n"
                                    + (trace.controller_info if trace.controller_info else "阶跃指标基于整个观测窗口；“—”表示不适用或窗口内未达到。扰动会影响调节时间。")
                                    + ("  额外时延未在设计中补偿。" if config.controller != "pid" and config.delay else "")
                                    + ("\n" + self.model_context if self.model_context else ""))
        self.status.set(f"计算完成  /  {MODELS[config.model]}  /  {CONTROLLERS[config.controller]}  /  Ts = {config.dt:g} s")
        return True

    def draw_simulation(self):
        tr = self.trace
        series = [("目标 r", COLORS["orange"], tr.t, tr.r, True), ("输出 y", COLORS["blue"], tr.t, tr.y, False)]
        if self.last_config.noise or self.last_config.measurement_tf or self.last_config.measurement_quantum:
            series.insert(1, ("实际反馈（量化/低通后）", COLORS["raw"], tr.t, tr.measured, False))
            if tr.raw_measured:
                series.insert(1, ("原始测量（反馈处理前）", COLORS["purple"], tr.t, tr.raw_measured, True))
        controls = [("控制量 u", COLORS["green"], tr.t, tr.u, False)]
        if self.baseline:
            base, label = self.baseline
            series.append(("对照 y", COLORS["purple"], base.t, base.y, True))
            controls.append(("对照 u", COLORS["purple"], base.t, base.u, True))
        self.response_plot.set_data(series)
        self.control_plot.set_data(controls)

    def apply_preset(self):
        self.set_config(copy.deepcopy(PRESETS[self.preset.get()]))
        self.model_context = ""
        self._identified_signature = None
        self.run(background=True)

    def pin_baseline(self):
        if self.ensure_trace():
            c = self.last_config
            label = (f"Kp={c.kp:g} Ki={c.ki:g} Kd={c.kd:g}" if c.controller == "pid" else f"{c.controller.upper()} Qy={c.qy:g} R={c.effort:g}") + f" Ts={c.dt:g}"
            self.baseline = copy.deepcopy(self.trace), label
            self.draw_simulation()
            self.status.set("已固定对照：" + label)

    def clear_baseline(self):
        self.baseline = None
        if self.trace:
            self.draw_simulation()
        self.status.set("已清除对照曲线。")

    def guarded(self, action):
        try:
            action()
            return True
        except (OSError, ValueError, TypeError, UnicodeError) as exc:
            messagebox.showerror("操作未完成", str(exc), parent=self)
            self.status.set("操作未完成：" + str(exc))
            return False

    def save_config(self):
        if self.current_page == "signal":
            return self.signal_lab.save_parameters()
        def action():
            c = self.get_config()
            path = filedialog.asksaveasfilename(parent=self, defaultextension=".json", initialfile="control_parameters.json", filetypes=[("参数文件", "*.json")])
            if path:
                Path(path).write_text(json.dumps(asdict(c), ensure_ascii=False, indent=2), encoding="utf-8")
                self.status.set("参数已保存：" + path)
        self.guarded(action)

    def load_config(self):
        if self.current_page == "signal":
            return self.signal_lab.load_parameters()
        path = filedialog.askopenfilename(parent=self, filetypes=[("参数文件", "*.json")])
        if path:
            def action():
                c = Config.from_dict(json.loads(Path(path).read_text(encoding="utf-8-sig")))
                self.set_config(c)
                self.show_page("sim")
                self.model_context = ""
                self._identified_signature = None
                self.run(background=True)
            self.guarded(action)

    def export_csv(self):
        if not self.ensure_trace():
            return
        path = filedialog.asksaveasfilename(parent=self, defaultextension=".csv", initialfile="response.csv", filetypes=[("实验数据", "*.csv")])
        if path:
            if self.guarded(lambda: Path(path).write_text(csv_text(self.trace), encoding="utf-8-sig", newline="")):
                self.status.set("数据已导出：" + path)

    def export_svg(self):
        if not self.ensure_trace():
            return
        path = filedialog.asksaveasfilename(parent=self, defaultextension=".svg", initialfile="response.svg", filetypes=[("矢量图", "*.svg")])
        if path:
            if self.guarded(lambda: Path(path).write_text(self.response_plot.svg(), encoding="utf-8")):
                self.status.set("响应图已导出：" + path)

    def export_report(self):
        if not self.ensure_trace():
            return False
        try:
            config = self.get_config()
        except (ValueError, TypeError) as exc:
            self.status.set("报告未生成：" + str(exc))
            return False
        frequency = self.matching_frequency(config)
        frequency_note = ""
        if frequency is None:
            try:
                from controllab.core.frequency_analysis import analyze_frequency
                frequency = analyze_frequency(config)
            except Exception as exc:
                frequency_note = "频域分析未完成：" + str(exc)
        health = self.review_health.report_payload() or self.capture_health.report_payload()
        review = self.review_panel.report_payload()
        path = filedialog.asksaveasfilename(parent=self, defaultextension=".html",
                                            initialfile=report_filename(),
                                            filetypes=[("实验报告", "*.html")])
        if not path:
            return False
        def action():
            report = build_report(
                config=config, trace=self.trace, metrics=metrics(self.trace, config.limit),
                frequency=frequency,
                health=(health or {}).get("health"),
                diagnosis=(health or {}).get("diagnosis"),
                review=review,
                source={"name": self.trace.label, "kind": "本地仿真"},
                note=frequency_note or "时域、频域、体检与诊断来自同一份参数与快照。")
            write_report(path, report)
            self.status.set("实验报告已导出：" + path)
        return self.guarded(action)

    def export_controller(self):
        if not self.ensure_trace():
            return
        if self.last_config.controller != "pid":
            messagebox.showinfo("控制器导出", "当前 C 导出对应 PID / 串级模块。LQR 与 MPC 可以保存完整参数和仿真数据。", parent=self)
            return
        folder = filedialog.askdirectory(parent=self, title="选择控制器导出目录")
        if not folder:
            return
        targets = [Path(folder) / name for name in ("control_pid.h", "control_pid.c", "control_parameters.json")]
        if any(p.exists() for p in targets) and not messagebox.askyesno("覆盖确认", "目录中已有同名导出文件，是否替换？", parent=self):
            return
        def action():
            header, source = export_c(self.last_config)
            for path, text in zip(targets, (header, source, json.dumps(asdict(self.last_config), ensure_ascii=False, indent=2))):
                path.write_text(text, encoding="utf-8")
            self.status.set("已导出 control_pid.c / .h 和参数；按固定 Ts 调用，使用前配置实际输入输出单位。")
        self.guarded(action)

    def receive_recording(self, data, navigate=False, live=False):
        self.signal_lab.set_data(data["t"], data["signal"], data.get("truth"), data.get("name", "设备采集"),
                                 u=data.get("u"), r=data.get("r"), live=live,
                                 seq=data.get("seq"), transport_stats=data.get("transport_stats"),
                                 **{key: data.get(key) for key in ("channels", "channel_units", "active_channel", "calibration")})
        if navigate:
            self.show_page("signal")

    def send_identification(self, data):
        self.identification.set_data(data)
        self.show_page("data")

    def apply_identified_model(self, result, record, processed=False):
        try:
            if not result.transferable:
                raise ValueError("辨识验证尚未通过，请检查候选比较与数据质量。")
            recommendation = getattr(result, "recommended_config", {})
            if recommendation:
                config = Config.from_dict(recommendation)
            else:
                # The existing ARX/step modes identify only a first-order object.
                # Use a conservative PI seed so stale LQR/cascade choices cannot leak in.
                dt, gain, tau, delay = result.stats["dt"], result.gain, result.tau, result.delay
                lam = max(tau, 4*delay, 10*dt)
                kp = tau / (gain * (lam+delay))
                ti = min(tau, 4*(lam+delay))
                config = Config(gain=gain, tau=tau, delay=delay, dt=dt,
                                kp=kp, ki=kp/ti, kd=0, duration=min(120, 60000*dt, max(1, 7*tau+delay))).validate()
        except (ValueError, TypeError, KeyError) as exc:
            self.status.set("该辨识模型超出当前仿真范围：" + str(exc))
            return False
        self.set_config(config)
        self.baseline = None
        self._model_offset = result.offset
        origin = "初始输出原点" if config.model in ("position", "double") else "零输入输出偏置"
        self.model_context = f"辨识模型 / {origin} {result.offset:.6g}；Δy = y − {result.offset:.6g}，目标表示增量。已选 {MODELS[config.model]} / {CONTROLLERS[config.controller]}。"
        if config.cascade:
            self.model_context += " 串级实际运行需要速度反馈；现有 CL1 的 u / y / r 不包含速度。"
        self._identified_signature = model_signature(config)
        if processed:
            self.model_context += "  来自处理后的数据，请用原始记录复核。"
        self.show_page("sim")
        self.control_tabs.select(self.manual_page)
        self.run(background=True)
        return True

    def import_review_recording(self):
        self.show_page("signal")
        self.signal_lab.import_data()
        self.status.set("映射 t / 原始 y / 实际 u / 目标 r 后，回第 5 步点击“使用当前记录”。")

    def register_deployed_config(self):
        try:
            config = self.get_config()
            offset = self._model_offset if self._identified_signature == model_signature(config) else 0.0
            self.review_panel.register_config(config, offset, confirmed=False)
        except (ValueError, TypeError) as exc:
            self.status.set("参数未登记：" + str(exc))
            return False
        self.show_page("review")
        self.review_panel.note.set("此入口只复制当前设置。请在设备中应用并核对，再勾选“已核对采集时的实机参数”；CP1 下发需使用独立入口并完成回读。")
        frequency = self.matching_frequency(config)
        if frequency is not None:
            stats = frequency.stats
            if stats.get("closed_loop_stable") is False:
                self.review_panel.note.set("当前频域体检显示名义线性闭环不稳定，请返回控制页核查；已保留参数副本，尚未发送设备。")
            elif ((stats.get("phase_margin_deg") is not None and stats["phase_margin_deg"] < 30) or
                  (stats.get("gain_margin_db") is not None and stats["gain_margin_db"] < 6)):
                self.review_panel.note.set("当前模型的裕度偏小，请先查看频域依据并复核时延；参数已复制，尚未发送设备。")
        return True

    def adopt_refinement(self, result):
        if result.status != "recommended":
            return False
        config = Config.from_dict(asdict(result.config))
        self._tuning_undo = {"config": copy.deepcopy(self.get_config()), "context": self.model_context,
                             "signature": self._identified_signature, "baseline": self.baseline, "offset": self._model_offset}
        self.cancel_simulation()
        self.set_config(config)
        self._model_offset = (result.after_replay or result.before_replay).offset
        self._identified_signature = model_signature(config)
        self.model_context = f"实测复盘建议 / Δy = y − {self._model_offset:.6g}。已更新模型与局部参数；等待下一轮设备采集验证。"
        self.baseline = None
        self.control_tabs.select(self.manual_page)
        self.show_page("sim")
        self.run(background=True)
        return True

    def project_payload(self):
        lab = self.signal_lab
        baseline = None if self.baseline is None else {"trace": asdict(self.baseline[0]), "label": self.baseline[1]}
        identification = {"model_context": self.model_context, "model_offset": self._model_offset}
        if self.identification.result is not None:
            identification["result"] = {key: value for key, value in asdict(self.identification.result).items()
                                        if key not in ("fit_y", "one_step_y")}
        dataset = None if lab.dataset is None else {key: lab.dataset.get(key) for key in ("t", "signal", "truth", "u", "r", "name")}
        if dataset is not None:
            dataset.update({key: lab.dataset[key] for key in ("seq", "transport_stats", "channels", "channel_units", "active_channel", "calibration") if lab.dataset.get(key) is not None})
        return {"version": 1, "config": asdict(self.get_config()), "dataset": dataset,
                "signal_algorithm": lab.key(), "signal_params": lab.current_params(),
                "signal_params_cache": lab._parameter_cache, "identification": identification, "baseline": baseline,
                "review": self.review_panel.state_payload()}

    def save_experiment(self):
        path = filedialog.asksaveasfilename(parent=self, defaultextension=".clab.json", initialfile="experiment.clab.json", filetypes=[("完整实验", "*.clab.json"), ("JSON", "*.json")])
        if path and self.guarded(lambda: save_project(path, self.project_payload())):
            self.status.set("完整实验已保存：数据、算法系数、控制参数和对照曲线。")

    def restore_experiment(self, payload):
        payload = validate_project(payload)
        context = (payload.get("identification") or {}).get("model_context", "")
        if not isinstance(context, str):
            raise ValueError("辨识工作点说明必须是文本。")
        model_offset = (payload.get("identification") or {}).get("model_offset", 0.0)
        if isinstance(model_offset, bool) or not isinstance(model_offset, (int, float)) or not math.isfinite(model_offset):
            raise ValueError("辨识输出原点必须是有限数值。")
        data = payload["dataset"]
        if data:
            # Verify the actual numerical path before changing any visible state.
            process_signal(data["t"], data["signal"], payload["signal_algorithm"], payload["signal_params"], data.get("truth"))
        self.cancel_simulation()
        self.capture_health.invalidate("已打开新的实验，请重新选择记录体检。")
        self.frequency_panel.invalidate("实验参数已恢复，请重新分析频域。")
        self._tuning_undo = None
        self.tuning_panel.invalidate("已打开新的实验，请重新辨识并推荐。")
        self.tuning_panel.undo_button.configure(state="disabled")
        self.review_panel.restore_state(payload.get("review"))
        lab = self.signal_lab
        lab._parameter_cache = copy.deepcopy(payload["signal_params_cache"])
        lab._parameter_cache[payload["signal_algorithm"]] = copy.deepcopy(payload["signal_params"])
        lab.algorithm.set(ALGORITHMS[payload["signal_algorithm"]])
        if data:
            lab.set_data(data["t"], data["signal"], data.get("truth"), data.get("name", "实验数据"), u=data.get("u"), r=data.get("r"),
                         seq=data.get("seq"), transport_stats=data.get("transport_stats"),
                         **{key: data.get(key) for key in ("channels", "channel_units", "active_channel", "calibration")})
            self.identification.set_data({**data, "raw_signal": data["signal"], "signal": list(lab.result.processed)})
        else:
            lab.dataset, lab.result = None, None
            lab.name.set("尚未导入数据")
            lab.stats_text.set("")
            lab.feedback.set("请导入数据或从设备采集。")
            lab.rebuild_parameters()
            for plot in (lab.time_plot, lab.spectrum_plot, lab.residual_plot):
                plot.set_data([])
            self.identification.clear()
        self.set_config(Config.from_dict(payload["config"]))
        baseline = payload["baseline"]
        self.baseline = None if baseline is None else (Trace(**baseline["trace"]), baseline["label"])
        self.model_context = context
        self._model_offset = float(model_offset)
        self._identified_signature = (model_signature(self.get_config())
                                      if context else None)
        self.run(background=True)
        self.show_page("signal")

    def open_experiment(self):
        path = filedialog.askopenfilename(parent=self, filetypes=[("完整实验", "*.clab.json *.json")])
        if path and self.guarded(lambda: self.restore_experiment(load_project(path))):
            self.status.set("实验已恢复；辨识模型可在第 3 步重新验证，实测复盘设置也已恢复。")

    def reset_defaults(self, scope="current"):
        if scope not in ("current", "all"):
            raise ValueError("恢复范围无效。")
        lab, panel, review, debug = self.signal_lab, self.identification, self.review_panel, self.debug_panel
        self._reset_undo = {
            "variables": {k: v.get() for k, v in self.variables.items()},
            "steps": {k: v.get() for k, v in self.field_steps.items()},
            "context": self.model_context, "signature": self._identified_signature, "offset": self._model_offset,
            "baseline": self.baseline, "signal_algorithm": lab.algorithm.get(),
            "cache": copy.deepcopy(lab._parameter_cache), "signal_values": {k: v.get() for k, v in lab.values.items()},
            "step_cache": copy.deepcopy(lab._step_cache),
            "id": {k: getattr(panel, k).get() for k in ("method", "max_delay", "start", "end", "processed", "open_loop")},
            "review_config": copy.deepcopy(review.deployed_config),
            "review_vars": {k: getattr(review, k).get() for k in ("offset", "initial_rate", "goal", "confirmed")},
            "health_vars": (self.capture_health.source.get(), self.capture_health.bandwidth.get(), self.review_health.bandwidth.get()),
            "debug": {k: getattr(debug, k).get() for k in ("baud_var", "mode_var", "connection_kind")}}
        pages = {"signal", "data", "sim", "review", "debug"} if scope == "all" else {getattr(self, "_usage_page", "debug") if self.current_page == "help" else self.current_page}
        if "sim" in pages:
            self.frequency_panel.invalidate("已恢复默认参数，请重新分析频域。")
            self.cancel_simulation()
            self._tuning_undo = None
            self.tuning_panel.invalidate("参数已恢复默认，请重新计算推荐。")
            self.tuning_panel.undo_button.configure(state="disabled")
            self.set_config(Config())
            self.baseline, self.model_context, self._identified_signature, self._model_offset = None, "", None, 0.0
            for key, value in FIELD_STEPS.items():
                self.field_steps[key].set(value)
            self.run(background=True)
        if "signal" in pages:
            lab._parameter_cache, lab._step_cache = {}, {}
            lab.algorithm.set(ALGORITHMS["lowpass"])
            lab.rebuild_parameters()
        if "data" in pages:
            panel.method.set(panel.METHODS["auto"])
            panel.max_delay.set("10")
            panel.processed.set(False)
            panel.open_loop.set(False)
            if panel.dataset:
                panel.start.set(str(panel.dataset["t"][0]))
                panel.end.set(str(panel.dataset["t"][-1]))
            panel.invalidate()
        if "review" in pages:
            self.review_health.bandwidth.set("")
            review.invalidate("复盘条件已恢复默认，请重新登记对应实机参数。")
            review.deployed_config = None
            review.config_note.set("尚未登记实机所用参数。")
            review.offset.set("0")
            review.initial_rate.set("")
            review.goal.set(review.GOALS["balanced"])
            review.confirmed.set(False)
        connected = bool(debug.demo_parser or (debug.receiver and debug.receiver.status in ("connecting", "connected")))
        if "debug" in pages:
            self.capture_health.invalidate("已恢复体检条件，请重新计算；原始记录仍保留。")
            self.capture_health.bandwidth.set("")
            self.capture_health.source.set(next(iter(self.capture_health.sources)))
        if "debug" in pages and not connected:
            debug.baud_var.set("115200")
            debug.mode_var.set("CL1 / CRC16")
            debug.connection_kind.set("蓝牙串口 SPP")
        self.reset_menu.entryconfigure(3, state="normal")
        self.status.set("已恢复默认；采集数据、复盘记录与当前连接保留。可在“恢复默认”中撤销。" +
                        (" 连接期间端口设置保持原值。" if "debug" in pages and connected else ""))
        return True

    def undo_reset(self):
        state, self._reset_undo = self._reset_undo, None
        if state is None:
            return False
        self.cancel_simulation()
        for key, value in state["variables"].items():
            self.variables[key].set(value)
        for key, value in state["steps"].items():
            self.field_steps[key].set(value)
        self.update_fields()
        self.model_context, self._identified_signature, self._model_offset = state["context"], state["signature"], state["offset"]
        self.baseline = state["baseline"]
        lab = self.signal_lab
        lab._parameter_cache, lab._step_cache = state["cache"], state["step_cache"]
        lab.algorithm.set(state["signal_algorithm"])
        lab.rebuild_parameters()
        for key, value in state["signal_values"].items():
            lab.values[key].set(value)
        lab.apply(quiet=True)
        for key, value in state["id"].items():
            getattr(self.identification, key).set(value)
        self.identification.invalidate()
        review = self.review_panel
        if state["review_config"] is not None:
            review.register_config(state["review_config"])
        for key, value in state["review_vars"].items():
            getattr(review, key).set(value)
        source, capture_bw, review_bw = state["health_vars"]
        self.capture_health.source.set(source)
        self.capture_health.bandwidth.set(capture_bw)
        self.review_health.bandwidth.set(review_bw)
        debug = self.debug_panel
        if not (debug.demo_parser or (debug.receiver and debug.receiver.status in ("connecting", "connected"))):
            for key, value in state["debug"].items():
                getattr(self.debug_panel, key).set(value)
        self.run(quiet=True, background=True)
        self.reset_menu.entryconfigure(3, state="disabled")
        self.status.set("已撤销恢复默认；辨识、复盘与体检结果需重新计算。")
        return True

    def destroy(self):
        """Release scheduled work even when closed without saving a session."""
        if getattr(self, "_destroying", False):
            return
        self._destroying = True
        self._closed = True
        if hasattr(self, "_sim_generation") and hasattr(self, "status"):
            self.cancel_simulation()
        for name in ("pending", "_startup_id", "_sim_poll_id", "_usage_poll_id", "_reveal_id"):
            job = getattr(self, name, None)
            if job is not None:
                self.after_cancel(job)
                setattr(self, name, None)
        for name in ("tuning_panel", "review_panel", "frequency_panel", "design_panel", "deployment_panel", "capture_health",
                     "review_health", "signal_lab", "identification", "debug_panel"):
            panel = getattr(self, name, None)
            if panel is not None:
                panel.shutdown()
        # Deliver pending ttk theme notifications while their widgets still exist.
        self.update_idletasks()
        super().destroy()

    def close(self):
        self._closed = True
        self.cancel_simulation()
        if self.pending:
            self.after_cancel(self.pending)
        if self._startup_id:
            self.after_cancel(self._startup_id)
        self.after_cancel(self._sim_poll_id)
        self.after_cancel(self._usage_poll_id)
        self.tuning_panel.shutdown()
        self.review_panel.shutdown()
        self.frequency_panel.shutdown()
        self.design_panel.shutdown()
        self.deployment_panel.shutdown()
        self.capture_health.shutdown()
        self.review_health.shutdown()
        self.signal_lab.shutdown()
        self.identification.shutdown()
        self.debug_panel.shutdown()
        try:
            self.save_step_preferences()
            data = data_dir()
            data.mkdir(exist_ok=True)
            temp = data / "session.tmp"
            temp.write_text(json.dumps(asdict(self.last_config), ensure_ascii=False, indent=2), encoding="utf-8")
            temp.replace(data / "session.json")
        except OSError as exc:
            messagebox.showerror("参数未保存", f"无法保存上次使用的参数：{exc}", parent=self)
        self.destroy()


if __name__ == "__main__":
    try:
        import ctypes
        ctypes.windll.shcore.SetProcessDpiAwareness(1)
    except (AttributeError, OSError):
        pass
    App().mainloop()
