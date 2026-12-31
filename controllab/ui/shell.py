"""Shared shell for the engineering flow and direct analysis/teaching actions."""
import tkinter as tk
from tkinter import ttk

from controllab.ui.design_theme import PALETTE as P, FONT, MONO, TITLE_SIZE
from controllab.ui.page_viewport import WorkspaceViewport


def resize_handle(parent, panel, side, minimum, maximum):
    handle = tk.Frame(parent, width=6, bg=P["bg"], cursor="sb_h_double_arrow")

    def move(event):
        edge = handle.winfo_rootx() + event.x
        width = edge-panel.winfo_rootx() if side == "left" else panel.winfo_rootx()+panel.winfo_width()-edge
        panel.configure(width=max(minimum, min(maximum, width)))

    handle.bind("<B1-Motion>", move)
    handle.bind("<Enter>", lambda e: handle.configure(bg=P["line"]))
    handle.bind("<Leave>", lambda e: handle.configure(bg=P["bg"]))
    handle.pack(side=side, fill="y")
    return handle


def build_shell(app):
    rail = tk.Frame(app, bg=P["nav"], width=184)
    rail.pack(side="left", fill="y")
    rail.pack_propagate(False)
    handle = resize_handle(app, rail, "left", 176, 248)
    brand = tk.Frame(rail, bg=P["nav"])
    brand.pack(fill="x", padx=12, pady=(20,16))
    tk.Frame(brand, width=6, bg=P["accent"]).pack(side="left", fill="y", padx=(0,8))
    tk.Label(brand, text="ControlLab", font=(MONO, 13, "bold"), bg=P["nav"], fg=P["card"]).pack(side="left")
    ttk.Button(rail, text="工作空间", command=app.projects.open).pack(fill="x", padx=12, pady=4)
    app.nav_buttons = {}
    for key, label in (("debug", "01   采集验证"), ("signal", "02   数据处理"), ("data", "03   建模辨识"),
                       ("sim", "04   控制调试"), ("review", "05   实测复盘"), ("help", "使用说明   F1")):
        if key == "help":
            tk.Frame(rail, height=1, bg=P["focus"]).pack(fill="x", padx=16, pady=12)
            for title, action in (("系统分析", app.open_frequency), ("现代控制实验", app.open_modern_lab)):
                ttk.Button(rail, text=title, command=action).pack(fill="x", padx=12, pady=4)
        button = tk.Button(rail, text=label, command=lambda k=key: app.navigate_page(k),
                           bg=P["nav"], fg=P["nav_muted"], activebackground=P["accent"],
                           activeforeground=P["ink"], relief="flat", bd=0, anchor="w",
                           highlightthickness=1, highlightbackground=P["nav"], highlightcolor=P["accent"],
                           padx=10, pady=8, cursor="hand2")
        button.pack(fill="x", padx=8, pady=2)
        app.nav_buttons[key] = button
    body = ttk.Frame(app, padding=(8, 8, 12, 8))
    body.pack(side="left", fill="both", expand=True)

    def toggle():
        if rail.winfo_manager():
            rail.pack_forget()
            handle.pack_forget()
        else:
            rail.pack(side="left", fill="y", before=body)
            handle.pack(side="left", fill="y", before=body)

    header = ttk.Frame(body)
    header.pack(fill="x", pady=(0,8))
    ttk.Button(header, text="导航", width=5, command=toggle).pack(side="left")
    app.page_title = ttk.Label(header, font=(FONT, TITLE_SIZE, "bold"))
    app.page_title.pack(side="left", padx=12)
    file_button = ttk.Menubutton(header, text="实验文件", width=9)
    file_button.pack(side="right")
    app.project_menu = tk.Menu(file_button, tearoff=False)
    app.project_menu.configure(postcommand=lambda: app.projects.populate(app.project_menu))
    app.projects.populate(app.project_menu)
    file_button.configure(menu=app.project_menu)
    reset = ttk.Menubutton(header, text="恢复默认", width=9)
    reset.pack(side="right", padx=8)
    app.reset_menu = tk.Menu(reset, tearoff=False)
    app.reset_menu.add_command(label="当前页参数（保留数据）", command=lambda: app.reset_defaults("current"))
    app.reset_menu.add_command(label="全部实验参数（保留数据与连接）", command=lambda: app.reset_defaults("all"))
    app.reset_menu.add_separator()
    app.reset_menu.add_command(label="撤销上次恢复", command=app.undo_reset, state="disabled")
    reset.configure(menu=app.reset_menu)
    app.page_kicker = ttk.Label(header, textvariable=app.projects.title, foreground=P["muted"], width=14)
    app.page_kicker.pack(side="left", padx=8)
    app.page_subtitle = ttk.Label(header, foreground=P["blue"], font=(FONT, 9))
    app.page_subtitle.pack(side="left", fill="x", expand=True)
    app.host = WorkspaceViewport(body, app.nav_buttons)
    app.host.pack(fill="both", expand=True)
    app.pages = app.host.pages
    bar = app.statusbar = tk.Frame(body, bg=P["nav"])
    bar.pack(side="bottom", fill="x", pady=(8,0), before=app.host)
    tk.Frame(bar, width=4, bg=P["accent"]).pack(side="left", fill="y")
    app.device_state = tk.StringVar(app, "串口未连接")
    for var, color in ((app.device_state, "accent"), (app.status, "card")):
        side = "left" if var is app.status else "right"
        tk.Label(bar, textvariable=var, bg=P["nav"], fg=P[color], font=(FONT, 9), anchor="w").pack(
            side=side, fill="x", expand=side=="left", padx=8, pady=4)
