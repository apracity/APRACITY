"""Background execution and workbench lifecycle."""
import copy
import threading
from concurrent.futures import ThreadPoolExecutor
import tkinter as tk
from tkinter import ttk,messagebox,filedialog
import numpy as np

from controllab.ui.plot_widget import Plot
from controllab.ui.design_theme import PALETTE as P
from .domain import Diagram
from .editor import Editor
from .integration import Integration
from .engine import Engine
from .examples import LESSONS,example


def compute(model,engine,pause,cancel,single):
    engine=engine or Engine(model)
    while not cancel.is_set() and engine.tick():
        if single or pause.is_set(): break
    return engine


class Workbench(Integration,Editor):
    def __init__(self,app,folder=None):
        super().__init__(app,folder)
        self.pool=ThreadPoolExecutor(max_workers=1)
        self.cancel=threading.Event()
        self.pause=threading.Event()
        self.running=False
        self.result=self.previous=None
        self.auto=tk.BooleanVar(self,False)
        self.compare=tk.BooleanVar(self,False)
        self.time=tk.StringVar(self)
        self.step=tk.StringVar(self)
        self.solver=tk.StringVar(self)
        lessons=self.menu("案例")
        for i,(title,_) in enumerate(LESSONS):
            lessons.add_command(label=title,command=lambda j=i:self.lesson(j))
        for label,var in (("时长 s",self.time),("步长 s",self.step)):
            ttk.Label(self.bar,text=label).pack(side="left",padx=(6,2))
            box=ttk.Entry(self.bar,width=6,textvariable=var,justify="right")
            box.pack(side="left")
            box.bind("<Return>",self.configure_run)
            box.bind("<FocusOut>",self.configure_run)
        solver=ttk.Combobox(self.bar,width=5,state="readonly",values=("RK4","Euler"),textvariable=self.solver)
        solver.pack(side="left",padx=4)
        solver.bind("<<ComboboxSelected>>",self.configure_run)
        self.button("运行",self.start,True)
        self.button("暂停",lambda:self.pause.set())
        self.button("单步",lambda:self.start(True))
        self.button("停止",self.stop)
        self.edit.add_command(label="复位仿真",command=self.reset)
        self.edit.add_checkbutton(label="编辑后自动运行",variable=self.auto)
        self.file.add_command(label="导出全部信号 CSV…",command=self.export_csv)
        self.bind("<F5>",lambda e:self.start())
        side=ttk.Frame(self.bottom,width=185,padding=6)
        side.pack(side="left",fill="y")
        ttk.Label(side,text="示波器 · 多选通道").pack(anchor="w")
        ttk.Checkbutton(side,text="叠加上次结果",variable=self.compare,command=self.plot).pack(side="bottom")
        self.channels=tk.Listbox(side,width=18,selectmode="multiple",exportselection=False,bd=0,
                                selectbackground=P["nav"],selectforeground=P["accent"],activestyle="none")
        scroll=ttk.Scrollbar(side,command=self.channels.yview)
        self.channels.configure(yscrollcommand=scroll.set)
        scroll.pack(side="right",fill="y")
        self.channels.pack(fill="both",expand=True)
        self.channels.bind("<<ListboxSelect>>",self.channel_change)
        self.chart=Plot(self.bottom,"仿真输出","",height=170)
        self.chart.pack(fill="both",expand=True)
        self.chart.bind("<Shift-Button-1>",self.cursor)
        self.marks=[]
        self.keys=[]
        self.setup_transfer()
        self.lesson(0)
        if self.recovery.exists() and messagebox.askyesno("恢复","发现异常退出前的框图，是否恢复？",parent=self):
            try:
                self.replace(Diagram.load(self.recovery))
                self.owns_backup=True
                self.dirty=True
                self.titlebar()
            except (ValueError,OSError) as exc:
                self.note.set(str(exc))
        if self.recovery.exists() and not self.owns_backup:
            from uuid import uuid4
            self.recovery.rename(self.folder/("previous-"+uuid4().hex+".cldiagram.json"))

    def lesson(self,i):
        if self.leave():
            self.replace(example(i))
            self.note.set(LESSONS[i][1])
            self.board.fit()

    def sync(self):
        self.time.set(f"{self.m.duration:g}")
        self.step.set(f"{self.m.dt:g}")
        self.solver.set(self.m.solver)
        self.previous=None
        self.compare.set(False)
        self.chart.reset_view()

    def configure_run(self,event=None):
        try:
            params=float(self.time.get()),float(self.step.get()),self.solver.get()
            if params!=(self.m.duration,self.m.dt,self.m.solver):
                m=copy.copy(self.m)
                m.duration,m.dt,m.solver=params
                m.validate()
                self.before()
                self.board.model=m
                self.changed()
            return True
        except ValueError as exc:
            self.note.set("仿真设置无效 · "+str(exc))
            return False

    def changed(self):
        super().changed()
        if self.auto.get(): self.later("auto",300,self.start)

    def stop(self):
        self.cancel.set()
        for name in ("poll","auto"):
            if name in self.jobs:self.after_cancel(self.jobs.pop(name))
        self.running=False
        self.note.set("已停止，保留最后一次已显示的结果")

    def reset(self):
        self.invalidate()
        self.previous=None
        self.chart.reset_view()
        self.note.set("仿真状态已复位")

    def invalidate(self):
        self.stop()
        if self.result is not None: self.previous=self.result
        self.result=None
        self.keys=[]
        self.channels.delete(0,"end")
        self.chart.set_data([])
        self.note.set("按 F5 运行 · 拖动输出端接线 · Shift 单击图表两次测量差值")

    def start(self,single=False):
        if self.running or not self.configure_run(): return
        self.stop()
        self.board.error=None
        self.board.draw()
        self.cancel=token=threading.Event()
        self.pause=threading.Event()
        current=self.result
        if current and current.index>current.steps:
            self.previous=current
            current=None
        self.result=None
        self.running=True
        self.chart.set_data([])
        self.channels.delete(0,"end")
        self.note.set("计算中 · "+self.m.solver)
        job=self.pool.submit(compute,copy.deepcopy(self.m),current,self.pause,token,single)
        def poll():
            if token.is_set(): return
            if not job.done():
                self.later("poll",30,poll)
                return
            self.running=False
            try:
                self.result=job.result()
                self.render()
            except Exception as exc:
                self.note.set("仿真失败 · "+str(exc))
                self.board.error=next((k for k in self.m.blocks if "["+k+"]" in str(exc) or str(exc).startswith(k+" ")),None)
                self.board.draw()
        self.later("poll",10,poll)

    def render(self):
        e=self.result
        self.keys=list(e.data)
        self.channels.delete(0,"end")
        sinks=[w for w in self.m.wires if not self.m.blocks[w.dst].outputs]
        defaults=[(w.src,w.out) for w in sinks] or self.keys[:1]
        sinks.sort(key=lambda w:(w.dst,w.port))
        self.keys=list(dict.fromkeys([(w.src,w.out) for w in sinks]+self.keys))
        chosen=list(map(tuple,self.m.probes)) or defaults
        self.labels={}
        for i,key in enumerate(self.keys):
            k,j=key
            b=self.m.blocks[k]
            label=next((w.name for w in self.m.wires if (w.src,w.out)==key and w.name),"")
            self.labels[key]=label or b.name+" "+b.outputs[j]
            self.channels.insert("end",self.labels[key])
            if key in chosen:self.channels.selection_set(i)
        self.plot()

    def probe(self,k,i):
        if self.result:
            self.channels.selection_set(self.keys.index((k,i)))
            self.channel_change()

    def channel_change(self,event=None):
        if self.result:
            self.m.probes=[list(self.keys[i]) for i in self.channels.curselection()][:64]
            self.dirty=True
            self.titlebar()
            self.later("recover",650,self.backup)
            self.plot()

    def plot(self):
        e=self.result
        if not e:return
        colors=("blue","orange","green","purple","third","compare","raw")
        series=[]
        self.marks=[]
        self.chart.delete("marker")
        for i,j in enumerate(self.channels.curselection()):
            key=self.keys[j]
            color=P[colors[i%len(colors)]]
            series.append((self.labels[key],color,e.time,e.data[key],False))
            if self.compare.get() and self.previous and key in self.previous.data:
                series.append(("旧 "+self.labels[key],color,self.previous.time,self.previous.data[key],True))
        self.chart.set_data(series)
        if series and len(e.time)>1:
            y=series[0][3]
            j=int(np.argmax(y))
            x0,x1=self.chart.visible_x_range()
            l,t,r,b,lo,hi,_=self.chart.geometry_data()
            if x0<=e.time[j]<=x1 and x1>x0:
                x=l+(e.time[j]-x0)*(r-l)/(x1-x0)
                py=b-(y[j]-lo)*(b-t)/(hi-lo)
                self.chart.create_oval(x-4,py-4,x+4,py+4,fill=P["accent"],outline=P["ink"],tags="marker")
        state="完成" if e.index>e.steps else "暂停"
        text=f"{state}  {e.time[-1]:.5g} s · {len(e.time)} 点"
        if series:
            y=np.asarray(series[0][3])
            peak=int(np.argmax(y))
            text+=f"   {series[0][0]}  当前 {y[-1]:.4g}   最小 {y.min():.4g}   最大 {y[peak]:.4g} @ {e.time[peak]:.4g}s   均值 {y.mean():.4g}   RMS {np.sqrt(y@y/len(y)):.4g}"
        self.note.set(" / ".join(e.warnings) or text)

    def cursor(self,event):
        if not self.chart.series:return "break"
        t=self.chart._x_value(event.x)
        _,_,xs,ys,_=self.chart.series[0]
        sample=self.chart.nearest_sample(xs,ys,t)
        if not sample:return "break"
        if len(self.marks)==2:
            self.marks.clear()
            self.chart.delete("marker")
        self.marks.append(sample)
        _,top,_,bottom,*_=self.chart.geometry_data()
        self.chart.create_line(event.x,top,event.x,bottom,fill=P["third"],tags="marker")
        t0,y0=self.marks[0]
        self.note.set(f"游标 {len(self.marks)}   t = {sample[0]:.6g} s    y = {sample[1]:.6g}    Δt = {sample[0]-t0:.6g} s    Δy = {sample[1]-y0:.6g}")
        return "break"

    def export_csv(self):
        if not self.result:
            self.note.set("请先运行仿真")
            return
        path=filedialog.asksaveasfilename(parent=self,defaultextension=".csv")
        if path:
            try: self.result.export(path)
            except OSError as exc:self.note.set(str(exc))

    def destroy(self):
        super().destroy()
        self.pool.shutdown(wait=False,cancel_futures=True)


def open_diagram(app):
    window=getattr(app,"diagram",None)
    if window is None or not window.winfo_exists():
        app.diagram=Workbench(app)
    else:
        window.deiconify()
        window.lift()
