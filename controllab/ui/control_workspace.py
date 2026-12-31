"""Layout composition. The App coordinator owns cross-page commands."""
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
    preset_button = ttk.Menubutton(bar, text="实验方案")
    preset_button.pack(side="left")
    presets = tk.Menu(preset_button, tearoff=False)
    for name in PRESETS:
        presets.add_command(label=name, command=lambda selected=name: app.apply_preset(selected))
    preset_button.configure(menu=presets)
    ttk.Button(bar, text="保存方案", command=app.projects.save_run).pack(side="left", padx=4)
    ttk.Button(bar, text="历史对比", command=app.projects.open).pack(side="left")
    toolbox = ttk.Menubutton(bar, text="实验工具")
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
    app.control_tabs.add(app.manual_page, text="手动调试与对照")
    app.control_tabs.add(app.tuning_page, text="从数据自动推荐参数")
    _manual(app, bar, scroll_class)
    _analysis_pages(app)


def _manual(app, bar, scroll_class):
    quick = ttk.Frame(app.manual_page)
    quick.pack(fill="x", pady=(4,8))
    content = ttk.Frame(app.manual_page)
    content.pack(fill="both", expand=True)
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
    ttk.Button(quick, text="取消", width=5, command=app.cancel_simulation).pack(side="right", padx=4)
    ttk.Button(bar, text="参数栏", command=toggle_parameters).pack(side="right", padx=4)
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
    cards = ttk.Frame(right)
    right.columnconfigure(0,weight=1)
    right.rowconfigure(1,weight=5,minsize=130)
    right.rowconfigure(2,weight=4,minsize=126)
    cards.grid(row=0,column=0,sticky="ew",pady=(0,6))
    for i, title in enumerate(("超调量", "上升时间 10–90%", "调节时间 ±2%", "末段平均误差")):
        card = ttk.Frame(cards, style="Panel.TFrame", padding=(8, 4))
        card.grid(row=0, column=i, sticky="nsew", padx=(0, 8 if i < 3 else 0))
        cards.columnconfigure(i, weight=1, uniform="metric")
        name = ttk.Label(card, text=title, style="Muted.TLabel", font=(FONT, 9))
        name.pack(anchor="w")
        value = ttk.Label(card, text="—", style="Value.TLabel",font=(MONO,23,"bold"))
        value.metric_font = tkfont.Font(app, family=MONO, size=15, weight="bold")
        value.configure(font=value.metric_font)
        value.pack(anchor="w")
        card.bind("<Configure>", lambda event, v=value, n=name: app.fit_metric(v, n))
        app.metric_values.append((name, value))
    app.response_plot = Plot(right, "目标与输出", "归一化输出", height=330)
    app.response_plot.grid(row=1,column=0,sticky="nsew",pady=(0,6))
    app.control_plot = Plot(right, "控制量", "归一化输入", height=200)
    app.control_plot.grid(row=2,column=0,sticky="nsew")
    tools = ttk.Frame(right)
    tools.grid(row=3,column=0,sticky="ew",pady=(6,0))
    app.show_error = tk.BooleanVar(app)
    ttk.Checkbutton(tools, text="误差", variable=app.show_error,
                    command=lambda: app.draw_simulation() if app.trace else None).pack(side="right")
    app.simulation_tools=tools
    app.simulation_progress = LoadingProgress(tools)
    for label, action in (("设为对照", app.pin_baseline), ("清除对照", app.clear_baseline)):
        button = ttk.Button(tools, text=label, command=action)
        button.pack(side="left", padx=(0, 7))
    export = ttk.Menubutton(tools, text="导出 ▾")
    export.pack(side="left", padx=(0, 7))
    menu = tk.Menu(export, tearoff=False)
    for label, action in (("导出 CSV", app.export_csv), ("导出图 SVG", app.export_svg),
                          ("导出报告", app.export_report), ("导出 C 控制器", app.export_controller)):
        menu.add_command(label=label, command=action)
    export.configure(menu=menu)
    app.export_menu = menu
    app.summary = ttk.Label(right, text="", foreground=COLORS["muted"], wraplength=850, font=(FONT, 9))
    app.summary.grid(row=4,column=0,sticky="ew",pady=(10,0))
    right.bind("<Configure>", lambda event: app.summary.configure(wraplength=max(300, event.width-10)))


def _analysis_pages(app):
    app.tuning_panel = TuningPanel(app.tuning_page, Plot, COLORS, FONT, app.status,
                                    app.tuning_source, app.get_config, app.adopt_tuning, app.undo_tuning,
                                    lambda: app.show_page("data"))
    app.tuning_panel.pack(fill="both", expand=True)
    app.frequency_page = ttk.Frame(app.control_tabs)
    app.control_tabs.add(app.frequency_page, text="频域体检与极点")
    app.frequency_panel = FrequencyPanel(app.frequency_page, Plot, COLORS, FONT, app.status,
                                          app.get_config, app.open_time_domain)
    app.frequency_panel.pack(fill="both", expand=True)
    app.design_page = ttk.Frame(app.control_tabs)
    app.control_tabs.add(app.design_page, text="经典设计与模型复验")
    app.design_panel = ControlDesignPanel(app.design_page, Plot, COLORS, FONT, app.get_config, app.adopt_robust_candidate)
    app.design_panel.pack(fill="both", expand=True)
    app.deployment_page = ttk.Frame(app.control_tabs)
    app.control_tabs.add(app.deployment_page, text="参数下发与回读")
    app.deployment_panel = DeploymentPanel(app.deployment_page, COLORS, FONT, app.get_config,
                                            on_verified=app.deployment_verified,
                                            is_capture_active=lambda: bool(app.debug_panel.receiver and app.debug_panel.receiver.status in ("connecting", "connected")))
    app.deployment_panel.pack(fill="both", expand=True)
