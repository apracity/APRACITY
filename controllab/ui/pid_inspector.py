"""Read-only inspector for a snapshot of a completed PID simulation."""
import tkinter as tk
from pathlib import Path
from tkinter import filedialog, messagebox, ttk

from controllab.core.pid_diagnostics import diagnostic_csv, pid_breakdown
from controllab.ui.design_theme import PALETTE as P
from controllab.ui.plot_widget import Plot


class PIDInspector(tk.Toplevel):
    def __init__(self, master):
        super().__init__(master)
        self.title("PID 分项诊断 · ControlLab")
        self.geometry("900x640")
        self.minsize(680, 460)
        frame = ttk.Frame(self, padding=12)
        frame.pack(fill="both", expand=True)
        row = ttk.Frame(frame)
        row.pack(fill="x")
        self.loop = tk.StringVar(self)
        self.selector = ttk.Combobox(row, textvariable=self.loop, state="readonly", width=15)
        self.selector.pack(side="left")
        self.selector.bind("<<ComboboxSelected>>", lambda event: self.draw())
        ttk.Button(row,text="导出分项 CSV",command=self.export).pack(side="right")
        self.terms = Plot(frame, "PID 各项贡献", "控制器输出")
        self.terms.pack(fill="both", expand=True, pady=6)
        self.actuator = Plot(frame, "限幅前后", "控制器输出")
        self.actuator.pack(fill="both", expand=True)
        self.info = ttk.Label(frame, wraplength=640, justify="left")
        self.info.pack(fill="x", pady=(6,0))

    def load(self, config, trace):
        self.config_snapshot, self.trace = config, trace
        self.names = {"位置外环":"outer", "速度内环":"inner"} if config.cascade else {"单环 PID":"single"}
        self.selector.configure(values=list(self.names))
        if self.loop.get() not in self.names:
            self.loop.set(next(iter(self.names)))
        self.terms.reset_view()
        self.actuator.reset_view()
        self.draw()

    def draw(self):
        loop = self.names[self.loop.get()]
        c, t = self.config_snapshot, self.trace.t
        data = self.channels = pid_breakdown(c,self.trace,loop)
        self.terms.unit = self.actuator.unit = "归一化速度指令" if loop == "outer" else "归一化输入"
        self.terms.set_data([(key.upper(),P[color],t,data[key],False) for key,color in
                             (("p","blue"),("i","green"),("d","orange"))])
        self.actuator.set_data([("请求 P+I+D",P["orange"],t,data["requested"],True),
                                ("限幅后指令",P["blue"],t,data["limited"],False)])
        limit = c.rate_limit if loop == "outer" else c.limit
        clipped = sum(raw != out for raw,out in zip(data["requested"][:-1], data["limited"][:-1]))
        self.info.configure(text=(
            f"仿真快照 · {self.loop.get()} · T={c.dt:g} s · {len(t)} 点 · 限幅 ±{limit:g} · 指令超限 {clipped*c.dt:.3f} s\n"
            f"积分分离 {sum(data['separation_block'])} 拍，抗饱和阻止积分 {sum(data['antiwindup_block'])} 拍。"
            "CSV 含本环设定、测量、误差、各项与冻结标志。入口再次打开时读取最新仿真。"))

    def export(self):
        loop = self.names[self.loop.get()]
        path = filedialog.asksaveasfilename(parent=self,defaultextension=".csv",
                                            initialfile=f"pid_{loop}.csv",filetypes=[("CSV","*.csv")])
        if path:
            try:
                Path(path).write_text(diagnostic_csv(self.trace.t,self.channels),encoding="utf-8-sig",newline="")
            except OSError as exc:
                messagebox.showerror("导出失败",str(exc),parent=self)
