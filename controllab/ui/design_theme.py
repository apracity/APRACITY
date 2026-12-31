"""Industrial terminal presentation; numerical routines do not depend on this module."""

from tkinter import ttk

FONT = "Microsoft YaHei UI"
MONO = "Consolas"
SPACE = 4
TITLE_SIZE, BODY_SIZE, DETAIL_SIZE = 13, 10, 9
ICON_SIZE, LINE_WIDTH = 16, 2
EDIT_DELAY_MS = 240
PANEL_WIDTH = 324
PALETTE = {
    "bg": "#eff1ef", "card": "#ffffff", "ink": "#202420", "muted": "#626862",
    "line": "#d3d7d0", "accent": "#e4eb21", "accent_hover": "#f5f873", "field": "#f0f1eb",
    "nav": "#1c211d", "nav_hover": "#353c31", "nav_muted": "#b8c0ae", "focus": "#5b654b",
    "blue": "#176994", "orange": "#9d632c", "green": "#3f7657", "purple": "#775274",
    "compare": "#007a89", "third": "#b04436",
    "raw": "#818b79", "grid": "#e6eae7", "grid_minor": "#f1f3f2", "disabled": "#858d7d",
}


def apply_styles(root, font):
    p = PALETTE
    s = ttk.Style(root)
    s.theme_use("clam")
    s.configure("TFrame", background=p["bg"])
    s.configure("Card.TFrame", background=p["card"])
    s.configure("Panel.TFrame", background=p["card"], borderwidth=0, relief="flat",
                bordercolor=p["line"], lightcolor=p["line"], darkcolor=p["line"])
    s.configure("TLabel", background=p["bg"], foreground=p["ink"], font=(font, 10))
    s.configure("Card.TLabel", background=p["card"])
    s.configure("Muted.TLabel", background=p["card"], foreground=p["muted"], font=(font, 9))
    s.configure("Rail.TLabel", background=p["bg"], foreground=p["muted"], font=(MONO, 9))
    s.configure("Value.TLabel", background=p["card"], foreground=p["ink"], font=(MONO, 23, "bold"))
    s.configure("TButton", padding=(7, 4), background=p["card"], foreground=p["ink"], borderwidth=1,
                bordercolor=p["line"], lightcolor=p["line"], darkcolor=p["line"], font=(font, 10), relief="solid")
    s.map("TButton", background=[("disabled", p["field"]), ("pressed", p["nav"]), ("active", p["field"])],
          foreground=[("disabled", p["disabled"]), ("pressed", p["card"])],
          bordercolor=[("focus", p["focus"]), ("active", p["focus"])])
    s.configure("TMenubutton", padding=(8, 4), font=(font, BODY_SIZE),
                background=p["card"], foreground=p["ink"], bordercolor=p["line"])
    s.configure("Accent.TButton", background=p["accent"], foreground=p["ink"], bordercolor=p["ink"],
                lightcolor=p["accent"], darkcolor=p["accent"], font=(font, 10, "bold"))
    s.map("Accent.TButton", background=[("disabled", p["field"]), ("pressed", p["ink"]), ("active", p["accent_hover"])],
          foreground=[("disabled", p["disabled"]), ("pressed", p["accent"]), ("active", p["ink"])],
          bordercolor=[("focus", p["ink"]), ("active", p["ink"])])
    s.configure("TEntry", fieldbackground=p["field"], foreground=p["ink"], padding=SPACE, bordercolor=p["line"],
                lightcolor=p["line"], darkcolor=p["line"], insertcolor=p["ink"])
    s.map("TEntry", fieldbackground=[("disabled", p["card"])], foreground=[("disabled", p["disabled"])],
          bordercolor=[("focus", p["focus"])])
    s.configure("TCombobox", padding=SPACE, fieldbackground=p["field"], background=p["field"], foreground=p["ink"],
                arrowcolor=p["ink"], bordercolor=p["line"], lightcolor=p["line"], darkcolor=p["line"])
    s.map("TCombobox", fieldbackground=[("readonly", p["field"])], selectbackground=[("readonly", p["field"])],
          selectforeground=[("readonly", p["ink"])], bordercolor=[("focus", p["focus"])])
    s.configure("TCheckbutton", background=p["card"], foreground=p["ink"], indicatorbackground=p["field"],
                indicatorforeground=p["ink"], indicatormargin=(0, 0, 7, 0))
    s.map("TCheckbutton", background=[("active", p["card"])], indicatorbackground=[("selected", p["accent"])])
    s.configure("TNotebook", background=p["bg"], borderwidth=0, tabmargins=(0, 0, 0, 0))
    s.configure("TNotebook.Tab", padding=(12, 6), background=p["field"], foreground=p["muted"], font=(font, 10),
                bordercolor=p["line"], lightcolor=p["line"], darkcolor=p["line"])
    s.map("TNotebook.Tab", background=[("selected", p["nav"]), ("active", p["card"])],
          foreground=[("selected", p["accent"]), ("active", p["ink"])])
    s.configure("Horizontal.TScale", background=p["nav_muted"], troughcolor=p["field"],
                bordercolor=p["card"], lightcolor=p["nav_muted"], darkcolor=p["nav_muted"],
                sliderlength=15, sliderthickness=12)
    s.map("Horizontal.TScale", background=[("active",p["focus"])])
    s.configure("Vertical.TScrollbar", background=p["line"], troughcolor=p["field"], bordercolor=p["line"],
                arrowcolor=p["ink"], lightcolor=p["line"], darkcolor=p["line"], arrowsize=12)
    s.map("Vertical.TScrollbar", background=[("active", p["focus"]), ("pressed", p["focus"])])
    s.configure("TSeparator", background=p["line"])
    s.configure("Treeview", rowheight=34, background=p["card"], fieldbackground=p["card"], foreground=p["ink"], font=(font, 10))
    s.map("Treeview", background=[("selected", p["accent"])], foreground=[("selected", p["ink"])])
    s.configure("Treeview.Heading", background=p["nav"], foreground=p["card"], font=(font, 10, "bold"), padding=8)
    root.option_add("*TCombobox*Listbox.background", p["card"])
    root.option_add("*TCombobox*Listbox.foreground", p["ink"])
    root.option_add("*TCombobox*Listbox.selectBackground", p["accent"])
    root.option_add("*TCombobox*Listbox.selectForeground", p["ink"])
