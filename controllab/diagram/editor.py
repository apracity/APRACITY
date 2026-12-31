"""Desktop graph document. Model edits own history, recovery and run invalidation."""
import copy
import json
from pathlib import Path
import tkinter as tk
from tkinter import ttk, filedialog, messagebox

import numpy as np

from .canvas import Board
from .domain import REGISTRY, Diagram, require
from controllab.paths import data_dir
from controllab.ui.design_theme import PALETTE as P, FONT


class Editor(tk.Toplevel):
    def __init__(self,app,folder=None):
        super().__init__(app)
        self.app=app
        self.geometry(f"{min(1580,self.winfo_screenwidth()-36)}x{min(980,self.winfo_screenheight()-90)}")
        self.minsize(1080,640)
        self.folder=Path(folder or data_dir())/"diagrams"
        self.folder.mkdir(exist_ok=True,parents=True)
        self.owns_backup=False
        self.recovery=self.folder/"recovery.cldiagram.json"
        self.recent=self.folder/"recent.json"
        self.path=None
        self.history=[]
        self.future=[]
        self.dirty=False
        self.jobs={}
        self.note=tk.StringVar(self,"从左侧拖入模块，实心端口拖向空心端口。右键平移，滚轮缩放。")
        self.zoom_label=tk.StringVar(self)
        self.bar=ttk.Frame(self,padding=(8,6))
        self.bar.pack(fill="x")
        self.file=self.menu("工程")
        self.edit=self.menu("编辑")
        for label,cmd in [("新建",self.new),("打开…",self.load),("保存",self.save),("另存为…",lambda:self.save(True)),
                          ("画布 SVG…",lambda:self.export("svg")),("画布 PNG…",lambda:self.export("png"))]:
            self.file.add_command(label=label,command=cmd)
        self.recent_menu=tk.Menu(self.file,tearoff=False)
        self.recent_menu.configure(postcommand=self.recent_files)
        self.file.add_cascade(label="最近文件",menu=self.recent_menu)
        self.button("撤销",self.undo)
        self.edit.add_command(label="重做    Ctrl+Y",command=lambda:self.undo(True))
        self.button("适应",lambda:self.board.fit())
        ttk.Label(self.bar,textvariable=self.zoom_label,width=5).pack(side="left",padx=5)
        tk.Label(self,textvariable=self.note,anchor="w",padx=10,pady=5,bg=P["nav"],fg=P["card"],font=(FONT,9)).pack(side="bottom",fill="x")
        self.vertical=tk.PanedWindow(self,orient="vertical",sashwidth=6,bd=0,bg=P["line"])
        self.vertical.pack(fill="both",expand=True)
        self.split=tk.PanedWindow(self,orient="horizontal",sashwidth=6,bd=0,bg=P["line"])
        self.vertical.add(self.split,minsize=210,stretch="always")
        self.palette=ttk.Frame(self.split,padding=8)
        self.split.add(self.palette,width=204,minsize=135,stretch="never")
        self.board=Board(self.split,self)
        self.split.add(self.board,minsize=350,stretch="always")
        pane=self.props=ttk.Frame(self.split,padding=8)
        self.split.add(pane,width=254,minsize=180,stretch="never")
        self.bottom=ttk.Frame(self.vertical)
        self.vertical.add(self.bottom,height=260,minsize=120,stretch="never")
        for label,cmd in [("复制",self.board.copy),("粘贴",self.board.paste),("删除",self.board.remove),
                          ("自动布局",self.board.layout),("放大",lambda:self.board.zoom(1.2)),
                          ("缩小",lambda:self.board.zoom(.83333))]:
            self.edit.add_command(label=label,command=cmd)
        self.edit.add_separator()
        for title,parent,child in [("模块库",self.split,self.palette),("属性",self.split,pane),("示波器",self.vertical,self.bottom)]:
            self.edit.add_command(label="切换"+title,command=lambda p=parent,c=child:p.paneconfigure(c,hide=not self.tk.getboolean(p.panecget(c,"hide"))))
        for key,cmd in [("s",self.save),("o",self.load),("n",self.new),("z",self.undo),("y",lambda:self.undo(True))]:
            self.bind("<Control-"+key+">",lambda e,f=cmd:f())
        self.library()
        self.protocol("WM_DELETE_WINDOW",self.close)
        self.inspect()
        self.titlebar()

    @property
    def m(self): return self.board.model

    def button(self,label,cmd,accent=False):
        b=ttk.Button(self.bar,text=label,width=max(4,len(label)+2),command=cmd,
                     style="Accent.TButton" if accent else "TButton")
        b.pack(side="left",padx=2)
        return b

    def menu(self,label):
        b=ttk.Menubutton(self.bar,text=label,width=5)
        b.pack(side="left",padx=2)
        menu=tk.Menu(b,tearoff=False)
        b.configure(menu=menu)
        return menu

    def library(self):
        ttk.Label(self.palette,text="模块库",font=(FONT,11,"bold")).pack(anchor="w")
        search=tk.StringVar(self)
        ttk.Label(self.palette,text="搜索名称或英文类型",foreground=P["muted"],font=(FONT,8)).pack(anchor="w")
        ttk.Entry(self.palette,textvariable=search,width=14).pack(fill="x",pady=6)
        tree=self.tree=ttk.Treeview(self.palette,show="tree",selectmode="browse")
        tree.column("#0",width=145,minwidth=80)
        scroll=ttk.Scrollbar(self.palette,command=tree.yview)
        tree.configure(yscrollcommand=scroll.set)
        scroll.pack(side="right",fill="y")
        tree.pack(fill="both",expand=True)
        def populate(*_):
            tree.delete(*tree.get_children())
            term=search.get().lower()
            for k,s in REGISTRY.items():
                if term not in (k+s.title+s.group).lower(): continue
                if not tree.exists(s.group):
                    tree.insert("","end",s.group,text=s.group,open=bool(term) or s.group=="信号源")
                tree.insert(s.group,"end",k,text=s.title)
        search.trace_add("write",populate)
        populate()
        def drop(e):
            x=e.x_root-self.board.winfo_rootx()
            y=e.y_root-self.board.winfo_rooty()
            if 0<x<self.board.winfo_width() and 0<y<self.board.winfo_height():
                self.add(tree.focus(),x,y)
        tree.bind("<ButtonRelease-1>",drop)
        tree.bind("<Double-Button-1>",lambda e:self.add(tree.focus()))
        tree.bind("<Return>",lambda e:self.add(tree.focus()))

    def add(self,kind,x=None,top=None,**params):
        if kind not in REGISTRY: return
        if x is None:
            shift=len(self.m.blocks)%5*22
            x,top=self.board.winfo_width()/2+shift,self.board.winfo_height()/2+shift
        u,v=self.board.world(x,top)
        self.before()
        key=self.m.add(kind,round((u-72)/10)*10,round((v-38)/10)*10,**params)
        self.board.selected={key}
        self.board.line=None
        self.changed()
        self.inspect()
        return key

    def inspect(self):
        for c in self.props.winfo_children(): c.destroy()
        board=self.board
        if board.line is not None:
            w=self.m.wires[board.line]
            var=tk.StringVar(self,w.name)
            ttk.Label(self.props,text="信号名称").pack(anchor="w")
            ttk.Entry(self.props,textvariable=var).pack(fill="x",pady=6)
            def rename():
                if len(var.get())<=60:
                    self.before()
                    w.name=var.get()
                    self.changed()
            ttk.Button(self.props,text="应用",command=rename).pack(fill="x")
            ttk.Button(self.props,text="断开",command=board.remove).pack(fill="x",pady=4)
            ttk.Label(self.props,text="拖动线段调整折点。拖动已连接的输入端可改接。",wraplength=155).pack()
            return
        if len(board.selected)!=1:
            ttk.Label(self.props,text="属性",font=(FONT,11,"bold")).pack(anchor="w")
            ttk.Label(self.props,text="双击或拖入模块\n选择模块编辑参数\n\nCtrl 多选  /  拖动框选\n右键平移  /  F 适应\n单击连线观察信号",justify="left",foreground=P["muted"]).pack(anchor="w",pady=12)
            return
        key=next(iter(board.selected))
        b=self.m.blocks[key]
        ttk.Label(self.props,text=b.spec.title+"   /   "+b.kind,font=(FONT,10,"bold")).pack(anchor="w")
        ttk.Label(self.props,text="输入 "+(" · ".join(b.inputs) or "—")+"\n输出 "+(" · ".join(b.outputs) or "—"),
                  wraplength=190,foreground=P["muted"]).pack(anchor="w",pady=5)
        buttons=ttk.Frame(self.props)
        buttons.pack(side="bottom",fill="x")
        ttk.Button(buttons,text="应用",width=6,command=self.apply).pack(side="left")
        ttk.Button(buttons,text="删除",width=6,command=board.remove).pack(side="right")
        from controllab.app import ScrollPanel
        scroll=ScrollPanel(self.props)
        scroll.pack(fill="both",expand=True)
        form=scroll.inner
        self.fields={}
        for k,v in dict(name=b.name,unit=b.unit,**b.params).items():
            if k in ("t","y"):
                ttk.Label(form,text=f"{k} · {len(v)} 点",style="Muted.TLabel").pack(anchor="w")
                continue
            row=ttk.Frame(form,style="Card.TFrame")
            row.pack(fill="x",pady=2)
            text={"name":"名称","unit":"单位","measurement":"微分先行","anti":"抗饱和","signs":"符号","period":"Ts / s","tf":"Tf / s","limit":"限幅"}.get(k,k)
            ttk.Label(row,text=text,style="Card.TLabel",font=(FONT,9)).pack(side="left")
            var=self.fields[k]=tk.StringVar(self,v if isinstance(v,str) else json.dumps(v))
            if type(v)==bool:
                ttk.Checkbutton(row,variable=var,onvalue="true",offvalue="false").pack(side="right")
            else:
                entry=ttk.Entry(row,textvariable=var,width=9,justify="right")
                entry.pack(side="right",fill="x",expand=True,padx=(5,0))
                entry.bind("<Return>",lambda e:self.apply())
            if k in ("gain","kp","ki","kd","tau","wn","zeta"):
                radius=max(abs(v)*2,1.)
                slider=ttk.Scale(form,from_=0.001 if k in ("tau","wn") else -radius,to=radius)
                slider.set(v)
                slider.configure(command=lambda val,sv=var:self.slide(sv,val))
                slider.pack(fill="x")
        if "num" in b.params:
            p=b.params
            poles=np.roots(p["den"])
            stable=all(abs(z)<1 if b.kind=="DTF" else z.real<0 for z in poles)
            info=f"零点 {np.roots(p['num']).round(3)}\n极点 {poles.round(3)}\n"+("稳定" if stable else "非渐近稳定")
        elif "kp" in b.params:
            info="Kp·e + ∫Ki·e dt + Kd·s/(Tf·s+1)·e\n微分先行使用 −测量值。"
        else:
            info={"continuous":"连续状态","discrete":"离散采样","source":"信号源","static":"即时运算 / 观察"}[b.spec.mode]
        ttk.Label(form,text=info,wraplength=162,style="Muted.TLabel").pack(anchor="w",pady=6)

    def slide(self,var,value):
        var.set(f"{float(value):.6g}")
        self.apply(False)

    def apply(self,rebuild=True):
        if len(self.board.selected)!=1: return
        key=next(iter(self.board.selected))
        b=copy.deepcopy(self.m.blocks[key])
        try:
            for k,var in self.fields.items():
                if k in ("name","unit"):
                    setattr(b,k,var.get())
                else:
                    b.params[k]=var.get() if type(b.params[k])==str else json.loads(var.get())
            b.validate()
            require(all(w.dst!=key or w.port<len(b.inputs) for w in self.m.wires),"先断开将被删除的端口")
        except (ValueError,TypeError,RecursionError) as exc:
            self.note.set(f"请检查 {k} · {exc}")
            return
        if self.m.blocks[key]!=b:
            self.before()
            self.m.blocks[key]=b
            self.changed()
        if rebuild: self.inspect()

    def before(self,old=None):
        self.history.append(old or copy.deepcopy(self.m))
        self.history=self.history[-30:]
        self.future.clear()

    def undo(self,redo=False):
        src,dst=(self.future,self.history) if redo else (self.history,self.future)
        if src:
            dst.append(self.m)
            self.board.model=src.pop()
            self.board.clear()
            self.sync()
            self.changed()

    def changed(self):
        self.dirty=True
        self.titlebar()
        self.board.error=None
        self.board.draw()
        self.invalidate()
        self.later("recover",650,self.backup)

    def later(self,key,ms,fn):
        if key in self.jobs: self.after_cancel(self.jobs.pop(key))
        def do():
            self.jobs.pop(key,None)
            fn()
        self.jobs[key]=self.after(ms,do)

    def titlebar(self):
        self.title(("• " if self.dirty else "")+(self.path.name if self.path else "未命名")+"   /   控制框图 · ControlLab Diagram")

    def backup(self):
        if self.dirty:
            try:
                self.m.save(self.recovery)
                self.owns_backup=True
            except (ValueError,OSError) as exc: self.note.set("恢复副本失败 "+str(exc))

    def leave(self):
        if not self.dirty: return True
        ans=messagebox.askyesnocancel("控制框图","是否保存当前框图？",parent=self)
        return self.save() if ans else ans is False

    def replace(self,m,path=None):
        self.invalidate()
        self.board.model=m
        self.board.clear()
        self.path=path
        self.history.clear()
        self.future.clear()
        self.dirty=False
        self.titlebar()
        self.sync()

    def new(self):
        if self.leave(): self.replace(Diagram())

    def paths(self):
        try:
            data=json.loads(self.recent.read_text(encoding="utf8"))
            return [x for x in data if type(x)==str][:6] if isinstance(data,list) else []
        except (ValueError,OSError): return []

    def remember(self):
        path=str(self.path)
        try: self.recent.write_text(json.dumps([path]+[x for x in self.paths() if x!=path][:5]),encoding="utf8")
        except OSError: self.note.set("无法记录最近文件")

    def recent_files(self):
        self.recent_menu.delete(0,"end")
        for p in self.paths():
            self.recent_menu.add_command(label=p,command=lambda path=p:self.load(path))

    def load(self,path=None):
        path=path or filedialog.askopenfilename(parent=self,filetypes=[("控制框图","*.cldiagram.json")])
        if path and self.leave():
            try:
                self.replace(Diagram.load(path),Path(path))
                self.remember()
            except (OSError,ValueError) as exc: messagebox.showerror("打开失败",str(exc),parent=self)

    def save(self,other=False):
        path=None if other else self.path
        path=path or filedialog.asksaveasfilename(parent=self,defaultextension=".cldiagram.json",filetypes=[("控制框图","*.cldiagram.json")])
        if not path: return False
        try:
            require(str(path).endswith(".cldiagram.json"),"请使用 .cldiagram.json 后缀")
            self.m.save(path)
            self.path=Path(path)
            self.dirty=False
            self.titlebar()
            self.remember()
            return True
        except (ValueError,OSError) as exc:
            messagebox.showerror("保存失败",str(exc),parent=self)
            return False

    def export(self,kind):
        path=filedialog.asksaveasfilename(parent=self,defaultextension="."+kind)
        if not path:return
        try:
            if kind=="svg": self.board.svg(path)
            else:
                from PIL import ImageGrab
                self.lift()
                self.update_idletasks()
                b=self.board
                x,y=b.winfo_rootx(),b.winfo_rooty()
                ImageGrab.grab((x,y,x+b.winfo_width(),y+b.winfo_height()),all_screens=True).save(path)
        except (ImportError,OSError,ValueError) as exc: self.note.set(str(exc))

    def close(self):
        if self.leave():
            self.destroy()

    def destroy(self):
        for job in self.jobs.values(): self.after_cancel(job)
        self.jobs.clear()
        self.invalidate()
        if self.owns_backup:
            try: self.recovery.unlink(missing_ok=True)
            except OSError: pass
        super().destroy()
