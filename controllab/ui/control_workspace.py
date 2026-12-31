"""Layout composition. The App coordinator owns cross-page commands."""
from functools import cached_property
import tkinter as tk
import tkinter.font as tkfont
from tkinter import ttk

from controllab.core.configuration import PRESETS
from controllab.ui.design_theme import FONT, MONO, PANEL_WIDTH, PALETTE as COLORS
from controllab.ui.shell import resize_handle
from controllab.ui.control_settings import ControlSettings
from controllab.ui.plot_widget import Plot
from controllab.ui.loading import LoadingProgress
from controllab.ui.tuning_ui import TuningPanel
from controllab.ui.frequency_ui import FrequencyPanel
from controllab.ui.control_design_ui import ControlDesignPanel
from controllab.ui.deployment_ui import DeploymentPanel


def build_simulation(app, scroll_class):
    page = app.pages["sim"]
    bar = ttk.Frame(page)
    bar.pack(fill="x", pady=(0, 4))
    app.preset = tk.StringVar(value=next(iter(PRESETS)))
    preset_button = ttk.Menubutton(bar, text="方案管理", width=8)
    preset_button.pack(side="left")
    presets = tk.Menu(preset_button, tearoff=False)
    presets.add_command(label="保存当前方案…", command=app.projects.save_run)
    presets.add_command(label="历史与对比…", command=app.projects.open)
    presets.add_separator()
    for name in PRESETS:
        presets.add_command(label=name, command=lambda selected=name: app.apply_preset(selected))
    preset_button.configure(menu=presets)
    toolbox = ttk.Menubutton(bar, text="工具", width=5)
    toolbox.pack(side="right")
    app.tools_menu = tk.Menu(toolbox, tearoff=False)
    app.tools_menu.add_command(label="仿真详情", command=app.show_simulation_details)
    app.tools_menu.add_command(label="PID 分项诊断", command=app.open_pid_inspector)
    app.tools_menu.add_separator()
    app.parameter_menu = tk.Menu(app.tools_menu, tearoff=False)
    app.parameter_menu.add_command(label="载入控制参数", command=app.load_config)
    app.parameter_menu.add_command(label="保存控制参数", command=app.save_config)
    app.tools_menu.add_cascade(label="控制参数文件", menu=app.parameter_menu)
    app.tools_menu.add_command(label="登记实机参数到复盘", command=app.register_deployed_config)
    toolbox.configure(menu=app.tools_menu)
    app.control_tabs = ttk.Notebook(page)
    app.control_tabs.pack(fill="both", expand=True)
    app.manual_page, app.tuning_page = ttk.Frame(app.control_tabs), ttk.Frame(app.control_tabs)
    app.control_tabs.add(app.manual_page, text="手动整定")
    app.control_tabs.add(app.tuning_page, text="自动整定")
    _manual(app, bar, scroll_class)
    _analysis_pages(app)


def _manual(app, bar, scroll_class):
    quick = app.manual_tools = ttk.Frame(bar)
    quick.pack(side="left", fill="x", expand=True, padx=6)
    content = ttk.Frame(app.manual_page)
    content.pack(fill="both", expand=True, pady=(4,0))
    left = ttk.Frame(content, style="Panel.TFrame", width=PANEL_WIDTH)
    left.pack(side="right", fill="y")
    left.pack_propagate(False)
    handle = resize_handle(content, left, "right", 304, 440)
    right = ttk.Frame(content)
    right.pack(side="left", fill="both", expand=True)

    def toggle_parameters():
        if left.winfo_manager():
            left.pack_forget()
            handle.pack_forget()
        else:
            left.pack(side="right", fill="y", before=right)
            handle.pack(side="right", fill="y", before=right)

    ttk.Button(quick, text="运行仿真", width=9, style="Accent.TButton",
               command=lambda: app.run(background=True)).pack(side="right")
    app.cancel_button = ttk.Button(quick, text="取消", width=4, command=app.cancel_simulation, state="disabled")
    app.cancel_button.pack(side="right", padx=4)
    app.tools_menu.add_command(label="显示 / 隐藏参数栏", command=toggle_parameters)
    app.editor = ControlSettings(left, scroll_class, app.status, app.schedule,
                                  lambda: app.run(background=True), app.control_method_changed, app.auto,
                                  toolbar=quick)
    app.editor.pack(fill="both", expand=True)
    # Existing integrations use these widget/variable handles. The editor owns them.
    app.variables, app.field_steps = app.editor.variables, app.editor.field_steps
    app.entries, app.field_adjusters = app.editor.entries, app.editor.field_adjusters
    app.field_labels, app.step_entries = app.editor.field_labels, app.editor.step_entries
    app.combos, app.field_frames = app.editor.combos, app.editor.field_frames
    app.observer_box = app.editor.observer_box
    app.observer_panel, app.observer_help = app.editor.observer_panel, app.editor.observer_help
    app.controller_help, app.formula = app.editor.controller_help, app.editor.formula
    _charts(app, right)


def _charts(app, right):
    app.metric_values = []
    cards = ttk.Frame(right, style="Card.TFrame")
    right.columnconfigure(0,weight=1)
    right.rowconfigure(1,weight=5,minsize=130)
    right.rowconfigure(2,weight=4,minsize=126)
    cards.grid(row=0,column=0,sticky="ew",pady=(0,6))
    for i, title in enumerate(("超调量", "上升时间 10–90%", "调节时间 ±2%", "末段平均误差")):
        card = ttk.Frame(cards, style="Card.TFrame", padding=(12, 3))
        card.grid(row=0, column=i, sticky="nsew", padx=0)
        cards.columnconfigure(i, weight=1, uniform="metric")
        name = ttk.Label(card, text=title, style="Muted.TLabel", font=(FONT, 9))
        name.pack(anchor="w")
        value = ttk.Label(card, text="—", style="Value.TLabel",font=(MONO,23,"bold"))
        value.metric_font = tkfont.Font(app, family=MONO, size=15, weight="bold")
        value.configure(font=value.metric_font)
        value.pack(side="left")
        value.reason = title
        value.bind("<Enter>", lambda e, v=value: app.status.set(v.reason))
        value.unit = ttk.Label(card,style="Muted.TLabel")
        value.unit.pack(side="left", padx=4)
        card.bind("<Configure>", lambda event, v=value, n=name: app.fit_metric(v, n))
        app.metric_values.append((name, value))
    app.response_plot = Plot(right, "目标与输出", "归一化输出", height=282)
    app.response_plot.grid(row=1,column=0,sticky="nsew",pady=(0,6))
    app.control_plot = Plot(right, "控制量", "归一化输入", height=228)
    app.control_plot.grid(row=2,column=0,sticky="nsew")
    tools = ttk.Frame(right)
    tools.grid(row=3,column=0,sticky="ew",pady=(6,0))
    app.response_plot.peer = app.control_plot
    app.control_plot.peer = app.response_plot
    app.show_error = tk.BooleanVar(app)
    ttk.Checkbutton(tools, text="误差", variable=app.show_error,
                    command=lambda: app.draw_simulation() if app.trace else None).pack(side="right")
    app.simulation_tools=tools
    app.simulation_progress = LoadingProgress(tools)
    def reset_charts():
        for chart in (app.response_plot, app.control_plot):
            chart.reset_view()

    def details():
        if app.summary.winfo_manager():
            app.summary.grid_remove()
        else:
            app.summary.grid()

    for label, action in (("固定对照", app.pin_baseline), ("清除", app.clear_baseline),
                          ("复位视图", reset_charts), ("更多指标", details)):
        button = ttk.Button(tools, text=label, width=len(label)+3, command=action)
        button.pack(side="left", padx=(0, 7))
    export = ttk.Menubutton(tools, text="导出", width=5)
    export.pack(side="left", padx=(0, 7))
    menu = tk.Menu(export, tearoff=False)
    for label, action in (("导出 CSV", app.export_csv), ("导出图 SVG", app.export_svg),
                          ("导出报告", app.export_report), ("导出 C 控制器", app.export_controller)):
        menu.add_command(label=label, command=action)
    export.configure(menu=menu)
    app.export_menu = menu
    app.summary = ttk.Label(right, text="", foreground=COLORS["muted"], wraplength=850, font=(FONT, 9))
    app.summary.grid(row=4,column=0,sticky="ew",pady=(10,0))
    app.summary.grid_remove()
    right.bind("<Configure>", lambda event: app.summary.configure(wraplength=max(300, event.width-10)))


def _analysis_pages(app):
    app.frequency_page = ttk.Frame(app.control_tabs)
    app.control_tabs.add(app.frequency_page, text="频域分析")
    app.design_page = ttk.Frame(app.control_tabs)
    app.control_tabs.add(app.design_page, text="补偿与复验")
    app.deployment_page = ttk.Frame(app.control_tabs)
    app.control_tabs.add(app.deployment_page, text="设备调试")


class ControlTasks:
    """Materialize secondary tool panes on first use, including programmatic access."""

    def select_task(self, event):
        selected = self.control_tabs.index("current")
        if selected == 0:
            self.manual_tools.pack(side="left", fill="x", expand=True, padx=6)
        else:
            self.manual_tools.pack_forget()
            getattr(self, ("", "tuning_panel", "frequency_panel", "design_panel", "deployment_panel")[selected])
        self.update_context()

    @cached_property
    def tuning_panel(self):
        panel = TuningPanel(self.tuning_page, Plot, COLORS, FONT, self.status,
                                        self.tuning_source, self.get_config, self.adopt_tuning, self.undo_tuning,
                                        lambda: self.show_page("data"))
        panel.pack(fill="both", expand=True)
        return panel

    @cached_property
    def frequency_panel(self):
        panel = FrequencyPanel(self.frequency_page, Plot, COLORS, FONT, self.status,
                                              self.get_config, self.open_time_domain)
        panel.pack(fill="both", expand=True)
        return panel

    @cached_property
    def design_panel(self):
        panel = ControlDesignPanel(self.design_page, Plot, COLORS, FONT, self.get_config, self.adopt_robust_candidate)
        panel.pack(fill="both", expand=True)
        return panel

    @cached_property
    def deployment_panel(self):
        panel = DeploymentPanel(self.deployment_page, COLORS, FONT, self.get_config,
                                                on_verified=self.deployment_verified,
                                                is_capture_active=lambda: bool(self.debug_panel.receiver and self.debug_panel.receiver.status in ("connecting", "connected")))
        panel.pack(fill="both", expand=True)
        return panel
