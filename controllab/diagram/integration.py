"""Explicit snapshot transfers; no device API."""
import copy
import csv
from dataclasses import replace
from pathlib import Path
import tkinter as tk
from tkinter import messagebox, filedialog, simpledialog, ttk
from uuid import uuid4

import numpy as np
from scipy.signal import ss2tf

from controllab.core.control_core import Trace,metrics
from .domain import require
from .engine import Engine


def equivalent(model,output):
    """Extract exact SISO state matrices by applying basis vectors to a linear graph."""
    m=copy.deepcopy(model)
    sources=[b for b in m.blocks.values() if not b.inputs]
    require(len(sources)==1 and sources[0].kind in ("Step","Constant"),"等效模型需要单一阶跃或常数输入")
    allowed={"First","Second","Integrator","Derivative","Low","High","Low2","Notch","Mass",
             "Motion","Speed","Position","TF","State","Sum","Gain","Step","Constant","Scope","Logger","Display"}
    for b in m.blocks.values():
        require(b.kind in allowed,"不支持线性化 "+b.name+"，请移除限幅、离散或非线性模块")
    source=sources[0]
    source.kind="Constant"
    source.params={"value":0.}
    e=Engine(m)
    size=sum(len(e.nodes[k].x) for k in e.cont)
    require(0<size<=16,"只支持 1 至 16 阶连续模型")
    def column(vector):
        x={}
        offset=0
        for k in e.cont:
            n=len(e.nodes[k].x)
            x[k]=vector[offset:offset+n]
            offset+=n
        source.params["value"]=vector[-1]
        values=e.evaluate(0.,x)
        dx=e.slopes(x,values)
        return [r for key in e.cont for r in dx[key]]+[values[output[0]][output[1]]]
    mat=np.array([column(v) for v in np.eye(size+1)]).T
    num,den=ss2tf(mat[:-1,:-1],mat[:-1,-1:],mat[-1:,:-1],mat[-1:,-1:])
    return np.trim_zeros(np.where(abs(num[0])<1e-10,0,num[0]),"f"),den


def plant(c):
    require(not c.delay,"该对象含时延，请单独建模时延后再使用")
    if c.model=="first": return "First",dict(gain=c.gain,tau=c.tau)
    if c.model=="second": return "Second",dict(gain=c.gain,wn=c.wn,zeta=c.zeta)
    if c.model=="position": return "Position",dict(gain=c.gain,tau=c.tau)
    require(c.model=="double","未知对象")
    return "TF",dict(num=[c.gain],den=[1.,0.,0.])


def import_pid(c):
    require(c.controller=="pid" and not c.cascade,"仅导入单环 PID")
    require(c.tf>0 and abs(c.b-1)<1e-10 and c.c in (0,1) and not c.integral_separation,
            "仅支持正滤波时间、b=1、c=0/1 且未启用积分分离的配置")
    return dict(kp=c.kp,ki=c.ki,kd=c.kd,tf=c.tf,limit=c.limit,period=c.dt,
                anti=c.antiwindup,measurement=c.c==0)


def trace_metrics(e,y):
    steps=[b for b in e.model.blocks.values() if b.kind=="Step"]
    if len(steps)!=1 or len(y)<6:return ""
    r=e.data[steps[0].id,0]
    if r==y or not r[-1]:return ""
    info=metrics(Trace(e.time,r,y,[],[],[]))
    def number(key):
        return "—" if info[key] is None else f"{info[key]:.4g}"
    return f"相对阶跃目标   上升 {number('rise')} s   超调 {number('overshoot')}%   调节 {number('settling')} s   末段误差 {number('tail_error')}"


class Integration:
    def setup_transfer(self):
        self.file.add_command(label="导出离散控制器 C99…",command=lambda:self.safe(self.generate_c))
        self.transfer=tk.Menu(self.file,tearoff=False)
        self.transfer.configure(postcommand=self.populate_transfer)
        self.file.add_cascade(label="工作空间与数据",menu=self.transfer)
        self.edit.add_command(label="所选信号统计与阶跃指标",command=lambda:self.safe(self.stats))
        self.edit.add_command(label="查看 XY 轨迹",command=lambda:self.safe(self.xy))

    def generate_c(self):
        from .codegen import export_c
        folder=filedialog.askdirectory(parent=self,title="选择空目录 · 输入源将变为外部输入")
        if folder:
            export_c(self.m,folder)
            self.note.set("已导出 C99 · 输入输出顺序见 controller_config.h")

    def safe(self,fn):
        try: fn()
        except (ValueError,TypeError,KeyError,OSError,IndexError,ArithmeticError,np.linalg.LinAlgError) as exc:
            messagebox.showerror("控制框图",str(exc),parent=self)

    def populate_transfer(self):
        menu=self.transfer
        menu.delete(0,"end")
        def add(label,cmd):
            menu.add_command(label=label,command=lambda:self.safe(cmd))
        add("导入辨识对象",self.from_fit)
        add("导入当前控制对象",lambda:self.from_config(self.app.get_config()))
        add("导入单环 PID 参数",self.from_pid)
        add("导入 CSV…",lambda:self.add("CSV"))
        for record in self.app.workspace.records:
            if record["kind"]=="data":
                add("输入 · "+record["name"],lambda item=record:self.from_data(item["dataset"]))
        menu.add_separator()
        add("当前信号送至信号处理",self.to_lab)
        add("等效传递函数与系统分析",self.analysis)
        add("保存框图快照到本机工作空间",self.snapshot)
        for path in sorted(self.folder.glob("graph-*.cldiagram.json")):
            add("恢复 · "+path.name[6:-15],lambda p=path:self.load(p))

    def snapshot(self):
        name=simpledialog.askstring("工作空间","框图名称",parent=self)
        if not name:return
        require(name.isalnum() and len(name)<=30,"请输入 1–30 个汉字、字母或数字")
        path=self.folder/f"graph-{name}-{uuid4().hex[:6]}.cldiagram.json"
        self.m.save(path)
        self.note.set("框图副本已保存在本机工作空间 · "+path.name)

    def add(self,kind,x=None,top=None,**params):
        if kind in ("CSV","Data") and not params:
            if kind=="Data":
                rows=[r for r in self.app.workspace.records if r["kind"]=="data"]
                if not rows:
                    self.note.set("请先在主窗口保存数据集，或从工程菜单导入 CSV")
                    return
                return self.from_data(rows[-1]["dataset"],x,top)
            path=filedialog.askopenfilename(parent=self,filetypes=[("CSV","*.csv")])
            if not path:return
            try:
                require(Path(path).stat().st_size<8000000,"CSV 超过 8 MB")
                with open(path,encoding="utf-8-sig",newline="") as f:
                    reader=csv.DictReader(f)
                    fields=reader.fieldnames or []
                    require(len(fields)>=2,"至少需要时间与数值两列")
                    column=simpledialog.askstring("CSV","第一列为秒。请选择信号列名 "+", ".join(fields[1:])[:160],
                                                   initialvalue="y" if "y" in fields else fields[1],parent=self)
                    if not column:return
                    require(column in fields[1:],"信号列不存在")
                    t,y=[],[]
                    for row in reader:
                        require(len(t)<100000,"输入超过 10 万点")
                        t.append(float(row[fields[0]]))
                        y.append(float(row[column]))
                    params=dict(t=t,y=y)
            except (OSError,ValueError,TypeError,csv.Error) as exc:
                self.note.set(str(exc))
                return
        try:return super().add(kind,x,top,**params)
        except (ValueError,TypeError) as exc:self.note.set(str(exc))

    def from_data(self,data,x=None,top=None):
        return self.add("Data",x,top,t=list(map(float,data["t"])),y=list(map(float,data["signal"])))

    def from_config(self,c):
        k,p=plant(c)
        self.add(k,**p)
        self.note.set("已导入增量对象 · 不含传感器、偏置和控制器")

    def from_fit(self):
        r=self.app.identification.result
        require(r and r.transferable and r.recommended_config,"请先完成可转用的系统辨识")
        from controllab.core.control_core import Config
        self.from_config(Config.from_dict(r.recommended_config))

    def from_pid(self):
        p=import_pid(self.app.get_config())
        self.add("DPID",**p)
        self.note.set("已导入参数 · 此处采用前向欧拉，微分先行时第二输入接测量值")

    def selected_channel(self):
        selection=self.channels.curselection()
        require(self.result and selection,"请先运行并选择一个信号")
        return self.keys[selection[0]]

    def to_lab(self):
        k=self.selected_channel()
        require(len(self.result.time)>=5,"至少需要 5 点")
        if not messagebox.askyesno("信号处理","用首个选中通道替换当前信号处理数据？",parent=self):return
        self.app.receive_recording(dict(t=self.result.time,signal=self.result.data[k],name="控制框图 · "+self.labels[k]),navigate=True)
        self.app.lift()

    def stats(self):
        key=self.selected_channel()
        e=self.result
        y=np.array(e.data[key])
        j=np.argmax(y)
        summary=trace_metrics(e,list(y))
        messagebox.showinfo(self.labels[key],f"峰值 {y[j]:.6g} @ {e.time[j]:.6g} s\n最小 {y.min():.6g}   均值 {y.mean():.6g}   RMS {np.sqrt(np.mean(y*y)):.6g}\n"+(summary or "当前信号无单阶跃跟踪指标"),parent=self)

    def xy(self):
        self.selected_channel()
        k=next((k for k,b in self.m.blocks.items() if b.kind=="XY"),None)
        require(k,"请先连接 XY 曲线模块")
        x,y=[np.array(self.result.data[idx]) for idx in self.result.inputs[k]]
        win=tk.Toplevel(self)
        win.title("XY · "+k)
        c=tk.Canvas(win,width=700,height=450,bg="white")
        c.pack(fill="both",expand=True)
        def draw(event):
            c.delete("all")
            pts=np.column_stack((40+(event.width-80)*(x-x.min())/(np.ptp(x) or 1),
                                  event.height-40-(event.height-80)*(y-y.min())/(np.ptp(y) or 1)))
            c.create_text(12,12,anchor="nw",text=f"X [{x.min():.5g}, {x.max():.5g}]     Y [{y.min():.5g}, {y.max():.5g}]")
            if len(x)>1:c.create_line(*pts.ravel().tolist(),fill="#176994",width=2)
        c.bind("<Configure>",draw)

    def analysis(self):
        num,den=equivalent(self.m,self.selected_channel())
        note=f"分子 {num.tolist()}\n分母 {den.tolist()}"
        if len(num)!=1 or len(den) not in (2,3) or min(den)<=0:
            messagebox.showinfo("连续等效模型",note+"\n系统分析仅接收一阶惯性或二阶标准型。",parent=self)
            return
        gain=num[0]/den[-1]
        c=self.app.get_config()
        fields=dict(model="first",tau=1/den[1]) if len(den)==2 else dict(
            model="second",wn=np.sqrt(den[2]),zeta=den[1]/2/np.sqrt(den[2]))
        c=replace(c,**fields,gain=gain,delay=0.,cascade=False).validate()
        if messagebox.askyesno("作为新被控对象",note+"\n替换控制设计对象、关闭串级和额外时延，并打开频域分析？",parent=self):
            self.app.set_config(c)
            self.app.open_frequency()
            self.app.lift()
