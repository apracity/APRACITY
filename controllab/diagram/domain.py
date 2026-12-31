"""Versioned scalar signal graph. No UI or solver dependencies."""
from dataclasses import dataclass, field, asdict
import copy
import json
import math
from pathlib import Path
import re
from uuid import uuid4


@dataclass
class Spec:
    title: str
    group: str
    inputs: tuple
    outputs: tuple
    defaults: dict
    mode: str


REGISTRY = {}


def register(kind, title, group, inputs=1, outputs=("y",), mode="static", **params):
    if isinstance(inputs, int):
        inputs = tuple(f"u{i+1}" for i in range(inputs))
    REGISTRY[kind] = Spec(title, group, inputs, outputs, params, mode)


for kind,title,p in [
    ("Step","阶跃",dict(t0=.2, value=1.)), ("Constant","常数",dict(value=1.)),
    ("Sine","正弦",dict(value=1.,hz=1.,phase=0.)), ("Ramp","斜坡",dict(slope=1.)),
    ("Square","方波",dict(hz=1.,value=1.)), ("Pulse","脉冲",dict(t0=.2,width=.5,value=1.)),
    ("Noise","白噪声",dict(seed=42,sigma=.05)), ("Chirp","线性扫频",dict(hz=1.,rate=1.,value=1.)),
    ("CSV","CSV 输入",dict(t=[0.,1.],y=[0.,1.])), ("Data","工作空间数据",dict(t=[0.,1.],y=[0.,1.]))]:
    register(kind,title,"信号源",0,mode="source",**p)
for kind,title,n,p in [
    ("Sum","加减器",2,dict(signs="+-")), ("Gain","增益",1,dict(gain=1.)),
    ("Product","乘法",2,{}),("Divide","除法",2,{}),("Abs","绝对值",1,{}),
    ("Function","数学函数",1,dict(fn="sin")), ("Min","最小值",2,{}), ("Max","最大值",2,{}),
    ("Select","信号选择",2,dict(index=0))]:
    register(kind,title,"运算",n,**p)
for kind,title,p in [
    ("Integrator","积分器",dict(x0=0.)),("Derivative","滤波微分",dict(tau=.05,x0=0.)),
    ("First","一阶惯性",dict(gain=1.,tau=.5,x0=0.)),
    ("Second","二阶振荡",dict(gain=1.,wn=5.,zeta=.4,x0=0.,v0=0.)),
    ("TF","连续传递函数",dict(num=[2.],den=[.5,1.],initial=[])),
    ("State","状态空间",dict(A=[[-2.]],B=[1.],C=[1.],D=0.,initial=[])),
    ("Mass","质量弹簧阻尼",dict(mass=1.,spring=2.,damping=.5,x0=0.,v0=0.)),
    ("Motion","机械运动",dict(mass=1.,spring=0.,damping=0.,x0=0.,v0=0.)),
    ("Speed","电机转速",dict(gain=1.,tau=.2,x0=0.)),
    ("Position","电机位置",dict(gain=1.,tau=.2,x0=0.,v0=0.)),
    ("Low","一阶低通",dict(tau=.05,x0=0.)),("High","高通",dict(tau=.05,x0=0.)),
    ("Low2","二阶低通",dict(wn=10.,zeta=.707,x0=0.,v0=0.)),
    ("Notch","陷波",dict(wn=10.,zeta=.3))]:
    register(kind,title,"滤波" if kind in ("Low","Low2","High","Notch") else "连续系统",mode="continuous",**p)
register("Motor","直流电机","连续系统",("电压","负载"),("电流","速度","位置"),"continuous",
         R=1.,L=.05,J=.02,B=.1,Kt=.5,Ke=.5,initial=[0.,0.,0.])
for kind,title,p in [
    ("DTF","离散传递函数",dict(num=[.2],den=[1.,-.8],initial=[])),
    ("Delay","纯延迟",dict(seconds=.1,x0=0.)),("Unit","单位延迟",dict(x0=0.)),
    ("Hold","零阶保持",dict(period=.02)),("Accumulator","离散积分",dict(x0=0.)),
    ("Mean","滑动平均",dict(count=8)),("EMA","指数平滑",dict(alpha=.2,x0=0.)),
    ("Rate","速率限制",dict(slope=1.,x0=0.)),("Relay","继电器",dict(low=-.1,high=.1))]:
    register(kind,title,"离散系统",mode="discrete",**p)
for kind,title,n,p in [
    ("Limit","饱和",1,dict(low=-1.,high=1.)),("Dead","死区",1,dict(width=.1)),
    ("Quantize","量化",1,dict(width=.1)),("Sign","符号",1,{}),
    ("Friction","摩擦",1,dict(coulomb=.1,damping=.05)),("Switch","开关",3,dict(threshold=0.))]:
    register(kind,title,"非线性",n,**p)
for kind in ("P","PI","PD","PID","DPID"):
    params=dict(kp=2.,limit=12.)
    if "I" in kind:
        params.update(ki=4.,anti=True,i0=0.)
    if "D" in kind.replace("DPID","PID"):
        params.update(kd=.01,tf=.02,measurement=False)
    if kind=="DPID":
        params.update(period=.01)
    register(kind,"离散 PID" if kind=="DPID" else kind,"控制器",
             mode="discrete" if kind=="DPID" else "continuous",**params)
for kind,title in [("Scope","示波器"),("Display","数值显示"),("Logger","记录器"),("XY","XY 曲线")]:
    register(kind,title,"观察",2 if kind=="XY" else 1,(),**({"channels":1} if kind=="Scope" else {}))


def finite(x):
    return type(x) in (float,int) and abs(x)<=1e12 and math.isfinite(x)


def require(ok, message):
    if not ok:
        raise ValueError(message)


@dataclass
class Block:
    id: str
    kind: str
    x: float
    y: float
    params: dict
    name: str
    unit: str = ""

    @property
    def spec(self):
        return REGISTRY[self.kind]

    @property
    def inputs(self):
        if self.kind=="Sum":
            return tuple(self.params["signs"])
        if self.kind=="Scope":
            return tuple(str(i+1) for i in range(self.params["channels"]))
        if self.params.get("measurement"):
            return ("误差","测量")
        return self.spec.inputs

    @property
    def outputs(self):
        return self.spec.outputs

    def validate(self):
        p=self.params
        require(self.kind in REGISTRY and isinstance(p,dict) and p.keys()==self.spec.defaults.keys(),"未知类型或参数")
        require(all(isinstance(x,str) and len(x)<=60 for x in (self.name,self.unit)) and self.name.strip(),"名称或单位无效")
        require(finite(self.x) and finite(self.y) and max(abs(self.x),abs(self.y))<1e6,"位置越界")
        for k,default in self.spec.defaults.items():
            v=p[k]
            if isinstance(default,float):
                require(finite(v),k+" 必须是有限数")
                if k in ("tau","tf","period","limit","mass","wn","L","J","R","width","seconds"):
                    require(v>0,k+" 必须大于零")
                if k in ("sigma","hz","coulomb") or (self.kind=="Rate" and k=="slope"):
                    require(v>=0,k+" 不能为负")
            elif isinstance(default,list):
                require(type(v) is list and len(v)<=(100000 if k in ("t","y") else 17),k+" 数组超限")
                for item in v:
                    if k=="A":
                        require(isinstance(item,list) and len(item)<=16 and all(map(finite,item)),"A 矩阵无效")
                    else:
                        require(finite(item),k+" 数值无效")
            else:
                require(type(v) is type(default),k+" 类型不符")
        if "den" in p:
            require(p["den"] and p["den"][0]!=0 and 0<len(p["num"])<=len(p["den"]),"分母首项不能为零，须为因果模型")
        if "initial" in p:
            n=len(p["den"])-1 if "den" in p else (3 if self.kind=="Motor" else len(p["A"]))
            require(len(p["initial"]) in (0,n),"初值长度应等于阶数")
        if "A" in p:
            n=len(p["A"])
            require(0<n<=16 and len(p["B"])==len(p["C"])==n and all(len(r)==n for r in p["A"]),"状态空间维度不符")
        if "t" in p:
            require(len(p["t"])==len(p["y"])>=2 and all(a<b for a,b in zip(p["t"],p["t"][1:])),"数据时间须递增且与输出等长")
        require(1<=p.get("channels",1)<=12 and 1<=p.get("count",1)<=10000,"通道数 1–12，窗口 1–10000")
        require(re.fullmatch("[+-]{1,12}",p.get("signs","+")),"加减端口请用 1–12 个 +/-")
        require(p.get("fn","sin") in ("sin","cos","exp","log","sqrt","tanh"),"可选 sin cos exp log sqrt tanh")
        require(0<=p.get("seed",0)<2**32 and p.get("index",0) in (0,1),"种子或选择序号无效")
        require(0<p.get("alpha",1)<=1 and p.get("low",0)<p.get("high",1),"平滑系数或上下限无效")


@dataclass
class Wire:
    src: str
    dst: str
    port: int = 0
    out: int = 0
    name: str = ""
    bend: float | None = None


@dataclass
class Diagram:
    blocks: dict = field(default_factory=dict)
    wires: list = field(default_factory=list)
    dt: float = .005
    duration: float = 4.
    solver: str = "RK4"
    view: list = field(default_factory=lambda:[1.,0.,0.])
    probes: list = field(default_factory=list)
    version: int = 1

    def add(self,kind,x=0,top=0,key=None,**params):
        key=key or "b"+uuid4().hex[:8]
        require(key not in self.blocks and kind in REGISTRY,"重复 ID 或未知模块")
        b=Block(key,kind,x,top,{**copy.deepcopy(REGISTRY[kind].defaults),**params},REGISTRY[kind].title)
        b.validate()
        self.blocks[key]=b
        return key

    def connect(self,src,dst,port=0,out=0,name="",bend=None):
        require(src in self.blocks and dst in self.blocks,"连接缺少端点")
        require(type(port)==type(out)==int and 0<=out<len(self.blocks[src].outputs) and 0<=port<len(self.blocks[dst].inputs),"端口不存在")
        require(not any(w.dst==dst and w.port==port for w in self.wires),"该输入已有信号，请先断开")
        require(isinstance(name,str) and len(name)<=60 and (bend is None or finite(bend) and abs(bend)<1e6),"线名或折点无效")
        self.wires.append(Wire(src,dst,port,out,name,bend))

    def validate(self):
        require(type(self.version)==int and self.version==1,"不支持的框图版本")
        require(finite(self.dt) and 1e-6<=self.dt<=10 and finite(self.duration) and self.dt<=self.duration<=1e5,"步长或时长越界")
        require(self.solver in ("Euler","RK4") and len(self.blocks)<=200 and len(self.wires)<=600,"求解器无效或图规模超限")
        require(isinstance(self.view,list) and len(self.view)==3 and all(map(finite,self.view)) and .2<=self.view[0]<=3,"视图无效")
        for key,b in self.blocks.items():
            require(key==b.id and re.fullmatch("[a-zA-Z0-9_]{1,48}",key),"ID 无效")
            try:
                b.validate()
            except ValueError as exc:
                raise ValueError(f"{key} · {exc}") from exc
        check=Diagram(self.blocks)
        for wire in self.wires:
            check.connect(**asdict(wire))
        require(isinstance(self.probes,list) and len(self.probes)<=64,"探针数量超限")
        for pair in self.probes:
            require(type(pair)==list and len(pair)==2 and pair[0] in self.blocks and type(pair[1])==int and 0<=pair[1]<len(self.blocks[pair[0]].outputs),"探针无效")
        return self

    def save(self,path):
        path=Path(path)
        raw=json.dumps(asdict(self.validate()),ensure_ascii=False,indent=2,allow_nan=False).encode()
        require(len(raw)<=12000000,"文件超过 12 MB")
        temp=path.with_name(path.name+"."+uuid4().hex+".tmp")
        temp.write_bytes(raw)
        temp.replace(path)

    @classmethod
    def load(cls,path):
        path=Path(path)
        require(path.stat().st_size<=12000000,"文件超过 12 MB")
        try:
            raw=json.loads(path.read_text(encoding="utf-8-sig"))
            require(raw.keys()==asdict(cls()).keys() and isinstance(raw["wires"],list),"文件字段不完整")
            raw["blocks"]={k:Block(**v) for k,v in raw["blocks"].items()}
            raw["wires"]=[Wire(**v) for v in raw["wires"]]
            return cls(**raw).validate()
        except (TypeError,KeyError,AttributeError,OverflowError,RecursionError) as exc:
            raise ValueError("框图文件结构错误") from exc
