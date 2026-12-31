"""Control configuration editor for the native simulation workspace."""
from dataclasses import asdict
import tkinter as tk
from tkinter import ttk

from controllab.core.configuration import BOUNDS, Config, MODELS, CONTROLLERS, SIGNALS, OBSERVERS
from controllab.core.parameter_adjust import adjust_numeric_text
from controllab.ui.design_theme import PALETTE as COLORS, FONT
from controllab.ui.parameter_slider import ParameterSlider, SliderRange

class StepButtons(dict):
    """Create +/- controls only when step editing or an integration requests them."""
    def __init__(self, editor):
        super().__init__()
        self.editor = editor

    def __missing__(self, key):
        parent = self.editor.sliders[key].master
        state = self.editor.entries[key].cget("state")
        buttons = tuple(ttk.Button(parent, text=label, width=2, state=state,
                                   command=lambda d=delta: self.editor.adjust_field(key, d))
                        for label, delta in (("−", -1), ("+", 1)))
        self[key] = buttons
        return buttons


class PrecisionEntry(ttk.Entry):
    """Round the unfocused display only. The bound value retains the exact text."""
    def __init__(self, parent, variable):
        self.raw = variable
        self.display = tk.StringVar(parent)
        self.editing = self.syncing = False
        super().__init__(parent, textvariable=self.display, width=10, justify="right")
        self.token = variable.trace_add("write", self.refresh)
        self.display.trace_add("write", self.commit)
        self.bind("<FocusIn>", lambda e: self.focus_changed(True))
        self.bind("<FocusOut>", lambda e: self.focus_changed(False))
        self.bind("<Destroy>", lambda e: self.raw.trace_remove("write", self.token))
        self.refresh()

    def refresh(self, *_):
        text = self.raw.get()
        if not self.editing:
            try:
                text = format(float(text), ".6g")
            except ValueError:
                pass
        if self.display.get() != text:
            self.syncing = True
            try:
                self.display.set(text)
            finally:
                self.syncing = False

    def commit(self, *_):
        if not self.syncing:
            self.raw.set(self.display.get())

    def focus_changed(self, editing):
        self.editing = editing
        self.refresh()
        if editing:
            self.selection_range(0, "end")


FIELD_STEPS = {"gain":"0.1", "tau":"0.01", "wn":"0.5", "zeta":"0.05", "kp":"0.1", "ki":"0.1",
               "kd":"0.01", "tf":"0.005", "limit":"0.1", "inner_kp":"0.1", "inner_ki":"0.1",
               "rate_limit":"0.1", "qy":"1", "qv":"0.1", "effort":"0.05", "horizon":"1", "smoothness":"0.05",
               "observer_pole_factor":"0.1", "observer_q":"0.00001", "observer_r":"0.001",
               "target":"0.1", "frequency":"0.1", "dt":"0.001", "duration":"0.5", "delay":"0.01", "noise":"0.01",
               "disturbance":"0.1", "disturb_at":"0.1", "b":"0.05", "c":"0.05", "integral_separation":"0.1",
               "measurement_tf":"0.005", "measurement_quantum":"0.001"}
FIELD_BOUNDS = {
    **BOUNDS, "horizon": (2, 60), "target": (-10000, 10000), "disturbance": (-10000, 10000),
    "observer_pole_factor": (1.5, 8), "observer_q": (1e-9, 1), "observer_r": (1e-9, 1e6),
    **{key: (0, 10000) for key in ("kp", "ki", "kd", "inner_kp", "inner_ki")},
}


class ControlSettings(ttk.Frame):
    """Own parameter widgets and validate a Config; callers decide when and where to simulate."""
    def __init__(self, parent, scroll_class, status, on_change, on_run, on_method, auto, toolbar=None):
        super().__init__(parent, style="Card.TFrame")
        self.status, self.on_change, self.on_run, self.on_method = status, on_change, on_run, on_method
        self.toolbar = toolbar
        self.variables, self.entries, self.combos = {}, {}, {}
        self.field_frames, self.field_labels, self.field_steps = {}, {}, {}
        self.field_adjusters = StepButtons(self)
        self.step_entries, self.step_labels, self.sliders = {}, {}, {}
        self.category = tk.StringVar(self, value="调参")
        self.show_steps = tk.BooleanVar(self, value=False)
        nav = ttk.Frame(self, style="Card.TFrame", padding=(10, 7))
        nav.pack(fill="x")
        self.group_box = ttk.Combobox(nav, textvariable=self.category, values=("调参","对象","工况","高级"), width=8, state="readonly")
        self.group_box.pack(side="left")
        self.group_box.bind("<<ComboboxSelected>>", lambda event: self.select_group())
        ttk.Checkbutton(nav, text="编辑步进", variable=self.show_steps, command=self.toggle_steps).pack(side="right")
        self.scroll = scroll_class(self)
        self.scroll.pack(fill="both", expand=True)
        self.groups = {key: ttk.Frame(self.scroll.inner, style="Card.TFrame") for key in self.group_box["values"]}
        tune, plant, experiment, advanced = (self.groups[key] for key in ("调参","对象","工况","高级"))
        self.combo(tune, "controller", "控制器", CONTROLLERS)
        self.field(tune, "limit", "输出限幅 ±U")
        self.pid_panel = ttk.Frame(tune, style="Card.TFrame")
        for key, label in (("kp","比例 Kp"),("ki","积分 Ki / s⁻¹"),("kd","微分 Kd / s")):
            self.field(self.pid_panel, key, label)
        self.weight_panel = ttk.Frame(tune, style="Card.TFrame")
        for key, label in (("qy","输出偏差权重 Qy"),("qv","变化率权重 Qv"),("effort","输入代价 R"),
                           ("horizon","预测步数 N"),("smoothness","指令变化代价 Δu")):
            self.field(self.weight_panel,key,label)

        self.combo(plant,"model","连续时间对象",MODELS)
        self.formula = ttk.Label(plant, style="Muted.TLabel", wraplength=245)
        self.formula.pack(anchor="w")
        for key,label in (("gain","对象增益 K"),("tau","时间常数 τ / s"),("wn","自然频率 ωn / (rad/s)"),("zeta","阻尼比 ζ")):
            self.field(plant,key,label)

        self.combo(experiment,"signal","目标信号",SIGNALS)
        for key,label in (("target","目标幅值"),("frequency","信号频率 / Hz"),("dt","采样周期 Ts / s"),
                          ("duration","实验时长 / s"),("delay","执行时延 / s"),("noise","测量噪声 σ"),
                          ("disturbance","对象输入扰动"),("disturb_at","扰动时刻 / s")):
            self.field(experiment,key,label)
        self.controller_help = ttk.Label(advanced, style="Muted.TLabel", wraplength=245)
        self.controller_help.pack(fill="x", pady=3)
        self.pid_options = ttk.Frame(advanced, style="Card.TFrame")
        for key,label in (("antiwindup","条件积分抗饱和"),("cascade","位置／速度串级")):
            self.variables[key] = tk.BooleanVar(self)
            ttk.Checkbutton(self.pid_options, text=label, variable=self.variables[key],
                            command=self.cascade_changed if key == "cascade" else self.on_change).pack(anchor="w")
        for key,label in (("tf","微分滤波 Tf / s"),("b","P 设定值权重 b"),("c","D 设定值权重 c"),("integral_separation","积分分离阈值 ε")):
            self.field(self.pid_options,key,label)
        self.inner_panel = ttk.Frame(advanced, style="Card.TFrame")
        for key,label in (("inner_kp","内环 Kp"),("inner_ki","内环 Ki / s⁻¹"),("rate_limit","外环限幅 ±速度")):
            self.field(self.inner_panel,key,label)
        self.observer_panel = ttk.Frame(advanced, style="Card.TFrame")
        self.observer_box = self.combo(self.observer_panel,"observer","速度估计",OBSERVERS)
        for key,label in (("observer_pole_factor","观测器极点倍数"),("observer_q","Kalman 过程方差 Q"),("observer_r","Kalman 测量方差 R")):
            self.field(self.observer_panel,key,label)
        self.observer_help = ttk.Label(self.observer_panel, text="观测器只使用 y/u，不弥补未建模动态；Q/R 为噪声方差。",
                                       style="Muted.TLabel", wraplength=245)
        self.observer_help.pack(fill="x", pady=3)
        for key,label in (("measurement_tf","测量低通 τ / s（0 旁路）"),("measurement_quantum","量化步长（0 关闭）")):
            self.field(advanced,key,label)
        ttk.Checkbutton(experiment,text="参数修改后自动计算",variable=auto).pack(anchor="w",pady=5)
        self.select_group()
        if toolbar is not None:
            for key, label in (("duration", "时长/s"), ("dt", "Ts/s")):
                ttk.Label(toolbar, text=label).pack(side="left", padx=(8,4))
                entry = PrecisionEntry(toolbar, self.variables[key])
                entry.configure(width=7)
                entry.pack(side="left")
                entry.bind("<KeyRelease>", lambda e: self.on_change() if e.keysym not in ("Up","Down","Return","Tab","Left","Right") else None)
                entry.bind("<Return>", lambda e: self.on_run())

    def select_group(self):
        for key, pane in self.groups.items():
            if key == self.category.get():
                pane.pack(fill="x")
            else:
                pane.pack_forget()
        self.scroll.canvas.yview_moveto(0)

    def toggle_steps(self):
        for key, entry in self.step_entries.items():
            label = self.step_labels[key]
            minus, plus = self.field_adjusters[key]
            if self.show_steps.get():
                minus.pack(side="left", before=self.sliders[key])
                plus.pack(side="right")
            else:
                minus.pack_forget()
                plus.pack_forget()
            if self.show_steps.get():
                entry.master.pack(fill="x", pady=(2, 0))
                entry.pack(side="right")
                label.pack(side="right", padx=3)
            else:
                entry.pack_forget()
                label.pack_forget()
                entry.master.pack_forget()

    def combo(self, parent, key, label, choices):
        var = self.variables[key] = tk.StringVar(self)
        quick = self.toolbar is not None and key in ("model", "signal")
        if quick:
            parent = self.toolbar
        else:
            ttk.Label(parent, text=label, style="Card.TLabel").pack(anchor="w", pady=(7, 4))
        box = ttk.Combobox(parent, values=list(choices.values()), textvariable=var, state="readonly")
        if quick:
            box.configure(width={"model": 9, "controller": 13, "signal": 5}[key])
            box.pack(side="left", padx=(0,4))
        else:
            box.pack(fill="x", pady=(0,5))
        box.bind("<<ComboboxSelected>>", lambda e: self.selection_changed(key))
        self.combos[key] = box
        return box

    def field(self, parent, key, label):
        frame = ttk.Frame(parent, style="Card.TFrame")
        self.field_frames[key] = frame
        frame.pack(fill="x", pady=3)
        caption = ttk.Frame(frame, style="Card.TFrame")
        caption.pack(fill="x", pady=(0, 3))
        title, _, unit = label.partition(" / ")
        name = ttk.Label(caption, text=title, style="Card.TLabel", font=(FONT, 9))
        name.pack(side="left")
        self.field_labels[key] = name
        step = tk.StringVar(value=FIELD_STEPS[key])
        self.field_steps[key] = step
        step_row = ttk.Frame(frame, style="Card.TFrame")
        step_entry = ttk.Entry(step_row, textvariable=step, width=7, justify="right")

        step_entry.bind("<FocusIn>", lambda event: self.status.set("步进决定每次 − / + 改变多少；先填正数，再点按钮。整数参数使用整数步进。"))
        self.step_entries[key] = step_entry
        self.step_labels[key] = ttk.Label(step_row, text="步进", style="Muted.TLabel")
        editor = ttk.Frame(frame, style="Card.TFrame")
        editor.pack(fill="x")
        var = tk.StringVar()
        self.variables[key] = var
        entry = PrecisionEntry(caption, var)
        entry.bind("<Control-BackSpace>", lambda e: self.reset_field(key))
        name.bind("<Double-Button-1>", lambda e: self.reset_field(key))
        name.configure(cursor="hand2")
        name.bind("<Enter>", lambda e: self.status.set(
            f"{label}   ·   范围 {FIELD_BOUNDS[key][0]:g} ～ {FIELD_BOUNDS[key][1]:g}   ·   双击名称恢复默认值"))
        self.entries[key] = entry
        entry.configure(width=10, font=("Consolas", 10))
        if key in ("kp","ki","kd","limit"):
            ttk.Label(caption, text=unit or "—", width=4, anchor="center", style="Muted.TLabel").pack(side="right")
        elif unit:
            name.configure(text=label)
        entry.pack(side="right", padx=(4, 0))

        def fine(event):
            if event.delta and entry.focus_get() is entry:
                return self.step_key(key, 1 if event.delta > 0 else -1)
        entry.bind("<MouseWheel>", fine)
        lower, upper = FIELD_BOUNDS[key]
        step_size = float(FIELD_STEPS[key])
        # Large ranges need finer control near typical gains and noise covariances.
        bend = None
        if (upper - lower) / step_size > 300:
            bend = lower if lower > 0 and upper / lower > 1000 else 4 * step_size
        limits = SliderRange(lower, upper, step=None if bend else step_size, bend=bend)
        slider = self.sliders[key] = ParameterSlider(editor, var, limits, self.on_change)
        slider.pack(side="left", fill="x", expand=True, padx=5)
        slider.bind("<Left>", lambda e: self.step_key(key, -1))
        slider.bind("<Right>", lambda e: self.step_key(key, 1))
        entry.bind("<KeyRelease>", lambda e: self.on_change() if e.keysym not in ("Up","Down","Return","Tab","Left","Right") else None)
        entry.bind("<Return>", lambda e: self.on_run())
        entry.bind("<Up>", lambda e: self.step_key(key, 1))
        entry.bind("<Down>", lambda e: self.step_key(key, -1))

    def reset_field(self, key):
        if str(self.entries[key].cget("state")) != "disabled":
            self.variables[key].set(str(getattr(Config(), key)))
            self.on_change()
        return "break"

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
        self.on_change()
        return True

    def cascade_changed(self):
        if self.variables["cascade"].get():
            self.variables["model"].set(MODELS["position"])
            self.variables["controller"].set(CONTROLLERS["pid"])
        self.update_fields()
        self.on_change()

    def selection_changed(self, key):
        if key == "controller" and self.variables["controller"].get() != CONTROLLERS["pid"]:
            self.variables["cascade"].set(False)
        if key == "model" and self.variables["model"].get() != MODELS["position"]:
            self.variables["cascade"].set(False)
        if key == "observer":
            self.status.set("速度估计仅用于 LQR / MPC；PID / 串级会忽略。观测器只使用 y/u，Q/R 需按实测噪声标定。")
        self.update_fields()
        self.on_change()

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
            self.sliders[key].state(["!disabled" if active else "disabled"])
            self.step_entries[key].configure(state="normal" if active else "disabled")
            for button in self.field_adjusters.get(key, ()):
                button.configure(state="normal" if active else "disabled")
            self.field_labels[key].configure(foreground=COLORS["ink"] if active else COLORS["disabled"])
        for key, active in enabled.items():
            row = self.field_frames[key]
            if active and not row.winfo_manager():
                siblings = row.master.winfo_children()
                following = next((w for w in siblings[siblings.index(row)+1:] if w.winfo_manager() == "pack"), None)
                row.pack(fill="x", pady=5, **({"before": following} if following else {}))
            elif not active:
                row.pack_forget()
        for pane, visible in ((self.pid_panel, is_pid), (self.weight_panel, not is_pid),
                              (self.pid_options, is_pid), (self.observer_panel, not is_pid),
                              (self.inner_panel, is_pid and self.variables["cascade"].get())):
            if visible and not pane.winfo_manager():
                pane.pack(fill="x")
            elif not visible:
                pane.pack_forget()
        pid_help = "按偏差调节 P、I、D；b/c 为设定值权重（c=0 对测量值微分，c>0 可产生微分冲击），ε 为积分分离阈值。"
        if self.variables["cascade"].get():
            pid_help = "两环共用 Ts。外环使用 P/I/D 与 b/c/ε（限幅 ±速度），内环保持 PI 调节速度。"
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
        self.on_method(is_pid)

    def set_config(self, config):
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
