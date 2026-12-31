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
    from controllab.diagram.workbench import open_diagram
    rail = tk.Frame(app, bg=P["nav"], width=162)
    rail.pack(side="left", fill="y")
    rail.pack_propagate(False)
    handle = resize_handle(app, rail, "left", 154, 232)
    brand = tk.Button(rail, text="ControlLab ‹", font=(MONO, 10, "bold"), bg=P["nav"],
                      fg=P["accent"], activebackground=P["nav_hover"], activeforeground=P["accent"],
                      bd=0, padx=0, cursor="hand2", relief="flat")
    brand.pack(fill="x", pady=10)
    app.nav_buttons = {}
    app.rail_items = {}
    footer = tk.Frame(rail, bg=P["nav"])
    footer.pack(side="bottom", fill="x", pady=6)
    for key, label in TITLES.items():
        parent = footer if key in ("settings", "help") else rail
        if key in ("debug", "lab", "settings"):
            tk.Frame(parent, height=1, bg=P["nav_hover"]).pack(fill="x", padx=12, pady=6)
        actions = {"diagram": lambda: open_diagram(app), "workspace": app.projects.open, "analysis": app.open_frequency,
                   "lab": app.open_modern_lab, "settings": lambda: settings(app),
                   "sim": app.open_time_domain}
        button = tk.Button(parent, text=label, command=actions.get(key, lambda k=key: app.navigate_page(k)),
                           bg=P["nav"], fg=P["nav_muted"], activebackground=P["accent"],
                           activeforeground=P["ink"], relief="flat", bd=0, anchor="w",
                           font=(FONT, 10), compound="left", padx=10, pady=6, cursor="hand2")
        button.icons = [icon(button, key, color) for color in (P["nav_muted"], P["ink"])]
        button.configure(image=button.icons[0])
        button.pack(fill="x", padx=7, pady=1)
        button.bind("<Enter>", lambda e, b=button, t=label: hover(b,t))
        button.bind("<Leave>", lambda e, b=button: leave(b))
        app.rail_items[key] = button
        if key not in ("analysis","settings","lab","workspace","diagram"):
            app.nav_buttons[key] = button
    app.active_rail = None
    body = ttk.Frame(app, padding=(8, 8, 12, 8))
    body.pack(side="left", fill="both", expand=True)

    def toggle():
        compact = bool(handle.winfo_manager())
        if compact:
            rail.expanded = rail.winfo_width()
            handle.pack_forget()
        else:
            handle.pack(side="left", fill="y", before=body)
        rail.configure(width=58 if compact else rail.expanded)
        brand.configure(text="»" if compact else "ControlLab ‹")
        for key, button in app.rail_items.items():
            button.configure(text="" if compact else TITLES[key], anchor="center" if compact else "w")
    brand.configure(command=toggle)
    app.toggle_sidebar = toggle
    header = ttk.Frame(body)
    header.pack(fill="x", pady=(0,8))
    ttk.Button(header, text="设置", width=5, command=lambda: settings(app)).pack(side="right")
    app.page_title = ttk.Label(header, font=(FONT, TITLE_SIZE, "bold"))
    app.page_title.pack(side="left", padx=(0,8))
    file_button = ttk.Menubutton(header, text="文件", width=5)
    file_button.pack(side="right")
    app.project_menu = tk.Menu(file_button, tearoff=False)
    app.project_menu.configure(postcommand=lambda: app.projects.populate(app.project_menu))
    app.projects.populate(app.project_menu)
    file_button.configure(menu=app.project_menu)
    reset = ttk.Menubutton(header, text="恢复", width=5)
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


TITLES = dict(workspace="工作空间", debug="数据采集", signal="信号处理", data="系统建模",
              analysis="系统分析", sim="控制设计", diagram="控制框图", review="实测复盘", lab="教学实验",
              settings="设置", help="使用帮助")

# Polylines on a shared 20 px grid, independent of the system symbol font.
GLYPHS = {
    "diagram": [[1,4,7,4,7,10,1,10,1,4],[7,7,14,7,14,12],[11,12,18,12,18,18,11,18,11,12]],
    "workspace": [[2,16,2,4,8,4,10,6,17,6,17,16,2,16],[2,9,17,9]],
    "debug": [[6,2,6,7],[13,2,13,7],[3,7,16,7,16,11,12,15,7,15,3,11,3,7],[10,15,10,18]],
    "signal": [[1,10,5,10,8,3,11,16,14,10,18,10]],
    "data": [[2,2,17,2,17,17,2,17,2,2],[2,8,17,8],[8,8,8,17]],
    "analysis": [[2,2,2,17,18,17],[5,13,9,7,12,10,17,3]],
    "sim": [[4,2,4,17],[10,2,10,17],[16,2,16,17],[2,6,6,6],[8,13,12,13],[14,8,18,8]],
    "review": [[2,9,4,5,9,2,15,4,18,10,15,16,9,18,4,15],[2,4,2,9,7,9],[10,6,10,10,14,12]],
    "lab": [[6,2,13,2],[8,2,8,7,2,17,17,17,11,7,11,2],[6,12,14,12]],
    "settings": [[2,6,10,2,17,6,17,14,10,18,2,14,2,6],[7,10,10,7,13,10,10,13,7,10]],
    "help": [[2,4,6,4,10,6,14,4,18,4,18,16,14,16,10,18,6,16,2,16,2,4],[10,6,10,17]],
}


def icon(parent, key, color):
    image = tk.PhotoImage(master=parent, width=22, height=21)
    for path in GLYPHS[key]:
        for i in range(0,len(path)-2,2):
            x,y,u,v = path[i:i+4]
            n = max(abs(u-x),abs(v-y))
            for j in range(n+1):
                a,b = round(x+(u-x)*j/n),round(y+(v-y)*j/n)
                image.put(color,to=(a,b,a+2,b+2))
    return image


def hover(button, title):
    if button["bg"] != P["accent"]:
        button.configure(bg=P["nav_hover"])
    if not button["text"]:
        tip = button.tip = tk.Toplevel(button)
        tip.overrideredirect(True)
        tip.geometry(f"+{button.winfo_rootx()+52}+{button.winfo_rooty()}")
        tk.Label(tip,text=title,bg=P["nav"],fg=P["card"],padx=9,pady=5).pack()


def leave(button):
    if button["bg"] != P["accent"]:
        button.configure(bg=P["nav"])
    if getattr(button,"tip",None):
        button.tip.destroy()
        button.tip = None


def settings(app):
    win = tk.Toplevel(app)
    win.title("设置  /  ControlLab")
    win.transient(app)
    pane = ttk.Frame(win, padding=20, style="Card.TFrame")
    pane.pack(fill="both", expand=True)
    ttk.Checkbutton(pane,text="控制参数修改后自动仿真",variable=app.auto).pack(anchor="w")
    ttk.Checkbutton(pane,text="在参数栏显示微调步进",variable=app.editor.show_steps,
                    command=app.editor.toggle_steps).pack(anchor="w",pady=10)
    ttk.Button(pane,text="完成",command=win.destroy).pack(anchor="e")
    win.bind("<Escape>",lambda e: win.destroy())
    win.grab_set()
