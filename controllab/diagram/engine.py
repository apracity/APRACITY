"""Compile feedthrough dependencies and integrate a coupled scalar signal network."""
from graphlib import TopologicalSorter, CycleError
import csv
import math
import random
import numpy as np
from scipy.signal import tf2ss
from .domain import require


def ticks(seconds, dt):
    n=round(seconds/dt)
    require(1<=n<=100000 and abs(seconds/dt-n)<1e-7,"周期或时延须为步长整数倍 (1–100000)")
    return n


def controller(p, inputs, state):
    error=inputs[0]
    sample=-inputs[1] if p.get("measurement") else error
    d=(sample-state[1])/p.get("tf",1.)
    raw=p["kp"]*error+state[0]+p.get("kd",0)*d
    y=max(-p["limit"],min(p["limit"],raw))
    i=p.get("ki",0)*error
    return y,[0. if p.get("anti") and i*(raw-y)>0 else i,d if "kd" in p else 0.]


class Node:
    def __init__(self,b,dt,warnings):
        self.b=b
        k,p=b.kind,b.params
        self.p=p
        self.k=k
        self.period=ticks(p.get("period",dt),dt)
        self.direct=bool(b.inputs)
        self.cont=b.spec.mode=="continuous"
        self.discrete=b.spec.mode=="discrete"
        self.x=[p.get("x0",0.)]
        self.held=None
        self.matrix=None
        if k in ("First","Speed","Low","Integrator","Second","Low2","Position","Motion","Mass","Motor","Unit","Delay","Accumulator"):
            self.direct=False
        if k in ("Second","Low2","Position","Motion","Mass","Notch"):
            self.x.append(p.get("v0",0.))
            if p.get("zeta",0)<0 or p.get("damping",0)<0 or p.get("spring",0)<0:
                warnings.append(b.id+" 可能不稳定")
        if k=="Motor":
            self.x=p["initial"] or [0.]*3
        if k=="Noise":
            self.rng=random.Random(p["seed"])
        if k=="Delay":
            self.x=self.x*ticks(p["seconds"],dt)
            self.pointer=0
        if k=="Mean":
            self.x=[]
        if k=="Relay":
            self.x=[p["low"]]
        if "kp" in p:
            self.x=[p.get("i0",0.),0.]
            self.direct=p["kp"]!=0 or p.get("kd",0)!=0
        if k in ("TF","DTF","State"):
            if k=="State":
                A=np.array(p["A"],float)
                B=np.array(p["B"],float)
                C=np.array(p["C"],float)
                D=p["D"]
            elif len(p["den"])==1:
                A,B,C,D=np.zeros((0,0)),np.zeros(0),np.zeros(0),p["num"][0]/p["den"][0]
            else:
                A,B,C,D=tf2ss(p["num"],p["den"])
                B,C,D=B[:,0],C[0],float(D[0,0])
            self.matrix=A,B,C,D
            self.direct=D!=0
            self.x=np.array(p["initial"] or [0.]*len(A),float)
            poles=np.linalg.eigvals(A)
            if any(abs(v)>=1 if self.discrete else v.real>=0 for v in poles):
                warnings.append(b.id+" 存在临界或不稳定极点")
            if self.cont and any(abs(v)*dt>1 for v in poles):
                warnings.append(b.id+" 极点相对步长过快，建议缩小步长")
        if p.get("tf",p.get("tau",1e9))<dt:
            warnings.append(b.id+" 步长大于滤波或惯性时间常数")

    def source(self,t):
        p,k=self.p,self.k
        v=p.get("value",1.)
        if k=="Constant": return v
        if k=="Step": return v if t>=p["t0"] else 0.
        if k=="Pulse": return v if p["t0"]<=t<p["t0"]+p["width"] else 0.
        if k=="Square": return v if (t*p["hz"])%1<.5 else -v
        if k=="Ramp": return t*p["slope"]
        if k=="Noise": return self.rng.gauss(0,p["sigma"])
        if k in ("CSV","Data"): return float(np.interp(t,self.times,self.samples))
        return v*math.sin(2*math.pi*t*(p["hz"]+.5*p.get("rate",0)*t)+p.get("phase",0))

    def output(self,u,x,t):
        k,p=self.k,self.p
        if not self.b.inputs: return self.source(t)
        a=u[0] if u else 0.
        if self.matrix is not None:
            _,_,C,D=self.matrix
            return float(C@x+D*a)
        if "kp" in p:
            return controller(p,u,x)[0] if self.direct else max(-p["limit"],min(p["limit"],x[0]))
        if k=="Motor": return tuple(x)
        if k=="Delay": return x[self.pointer]
        if k=="Sum": return sum(v if sign=="+" else -v for sign,v in zip(p["signs"],u))
        if k=="Gain": return a*p["gain"]
        if k=="Product": return a*u[1]
        if k=="Divide": return a/u[1]
        if k=="Abs": return abs(a)
        if k=="Min": return min(u)
        if k=="Max": return max(u)
        if k=="Select": return u[p["index"]]
        if k=="Function": return getattr(math,p["fn"])(a)
        if k=="Derivative": return (a-x[0])/p["tau"]
        if k=="High": return a-x[0]
        if k=="Notch": return a-2*p["zeta"]*p["wn"]*x[1]
        if k=="Hold": return a
        if k=="Limit": return max(p["low"],min(p["high"],a))
        if k=="Dead": return math.copysign(max(0,abs(a)-p["width"]),a)
        if k=="Sign": return float((a>0)-(a<0))
        if k=="Friction": return p["coulomb"]*((a>0)-(a<0))+p["damping"]*a
        if k=="Switch": return u[0] if u[1]>=p["threshold"] else u[2]
        if k=="Quantize": return round(a/p["width"])*p["width"]
        if k=="Relay": return p["high"] if a>=p["high"] else p["low"] if a<=p["low"] else x[0]
        if k=="Rate": return max(x[0]-self.rate,min(x[0]+self.rate,a))
        if k=="EMA": return x[0]+p["alpha"]*(a-x[0])
        if k=="Mean": return (sum(x)+a)/(len(x)+1)
        return x[0]

    def derivative(self,u,x):
        p,k=self.p,self.k
        a=u[0]
        if self.matrix is not None:
            A,B,_,_=self.matrix
            return A@x+B*a
        if "kp" in p: return controller(p,u,x)[1]
        if k=="Integrator": return [a]
        if k=="Position": return [x[1],(p["gain"]*a-x[1])/p["tau"]]
        if k=="Motor":
            i,w,_=x
            return [(a-p["R"]*i-p["Ke"]*w)/p["L"],(p["Kt"]*i-p["B"]*w-u[1])/p["J"],w]
        if k in ("Mass","Motion"):
            return [x[1],(a-p["spring"]*x[0]-p["damping"]*x[1])/p["mass"]]
        if k in ("Second","Low2","Notch"):
            w=p["wn"]
            return [x[1],(a if k=="Notch" else w*w*p.get("gain",1.)*a)-w*w*x[0]-2*p["zeta"]*w*x[1]]
        return [(p.get("gain",1.)*a-x[0])/p["tau"]]

    def commit(self,u,y,dt):
        k,p,x=self.k,self.p,self.x
        if k=="DTF": self.x=self.derivative(u,x)
        elif k=="DPID":
            self.x=[v+d*dt*self.period for v,d in zip(x,self.derivative(u,x))]
        elif k=="Delay":
            x[self.pointer]=u[0]
            self.pointer=(self.pointer+1)%len(x)
        elif k=="Unit": self.x=[u[0]]
        elif k=="Accumulator": self.x=[x[0]+dt*u[0]]
        elif k=="Mean":
            x.append(u[0])
            if len(x)>=p["count"]: x.pop(0)
        else: self.x=[y]


class Engine:
    """One tick records outputs before simultaneously advancing all states."""
    def __init__(self,model):
        self.model=model.validate()
        self.dt=h=model.dt
        self.steps=int(model.duration/h+1e-9)
        count=sum(len(b.outputs) for b in model.blocks.values())
        require(count and self.steps<=250000 and (self.steps+1)*count<=2500000,"空图或采样量超限，请减少时间、通道或增大步长")
        self.warnings=[]
        self.nodes={}
        self.inputs={k:[None]*len(b.inputs) for k,b in model.blocks.items()}
        for w in model.wires:
            self.inputs[w.dst][w.port]=(w.src,w.out)
        deps={}
        for key in sorted(model.blocks):
            b=model.blocks[key]
            ins=self.inputs[key]
            require(None not in ins,f"{b.name} [{key}] 存在悬空输入，检查端口")
            try:
                node=self.nodes[key]=Node(b,h,self.warnings)
                if b.kind in ("CSV","Data"):
                    node.times=np.array(b.params["t"])
                    node.samples=np.array(b.params["y"])
                if b.kind=="Rate": node.rate=b.params["slope"]*h
            except (ValueError,ArithmeticError) as exc:
                raise ValueError(f"{key} · {exc}") from exc
            if b.kind=="Sum":
                units={model.blocks[i].unit for i,_ in ins}-{""}
                require(len(units)<=1,f"{key} 加减器上游单位不一致")
            deps[key]=[i for i,_ in ins] if node.direct else []
        try:
            self.order=list(TopologicalSorter(deps).static_order())
        except CycleError as e:
            raise ValueError("直接馈通代数环，请检查连线 "+" → ".join(e.args[1])) from e
        self.active=[k for k in self.order if self.nodes[k].b.outputs]
        self.cont=[k for k in self.active if self.nodes[k].cont]
        self.sampled=[k for k in self.active if self.nodes[k].discrete]
        self.data={(k,i):[] for k in self.active for i in range(len(self.nodes[k].b.outputs))}
        self.time=[]
        self.index=0

    def read(self,k,values):
        return [values[key][i] for key,i in self.inputs[k]]

    def evaluate(self,t,states,inner=False):
        values={}
        for k in self.active:
            self.current=k
            n=self.nodes[k]
            if n.discrete and (inner or self.index%n.period):
                values[k]=n.held
                continue
            if inner and n.k in ("Noise","Step","Pulse","Square"):
                values[k]=n.held
                continue
            v=n.output(self.read(k,values) if n.direct else [],states.get(k,n.x),t)
            vals=v if isinstance(v,tuple) else (float(v),)
            if any(not math.isfinite(a) or abs(a)>1e12 for a in vals):
                raise ValueError("输出非有限或发散")
            values[k]=vals
            if not inner: n.held=vals
        return values

    def slopes(self,state,signals):
        result={}
        for k in self.cont:
            self.current=k
            result[k]=self.nodes[k].derivative(self.read(k,signals),state[k])
        return result

    def tick(self):
        if self.index>self.steps: return False
        t,h=self.index*self.dt,self.dt
        state={k:self.nodes[k].x for k in self.cont}
        try:
            signals=self.evaluate(t,state)
            self.time.append(t)
            for (k,i),seq in self.data.items():
                seq.append(float(signals[k][i]))
            if self.index<self.steps:
                if self.cont:
                    a=self.slopes(state,signals)
                    def stage(scale,d):
                        x={k:[v+h*scale*r for v,r in zip(state[k],d[k])] for k in self.cont}
                        return self.slopes(x,self.evaluate(t+h*scale,x,True))
                    if self.model.solver=="RK4":
                        b=stage(.5,a)
                        c=stage(.5,b)
                        d=stage(1.,c)
                        a={k:[(r+2*s+2*u+v)/6 for r,s,u,v in zip(a[k],b[k],c[k],d[k])] for k in self.cont}
                    for k in self.cont:
                        self.current=k
                        self.nodes[k].x=[v+h*r for v,r in zip(state[k],a[k])]
                        require(all(math.isfinite(x) and abs(x)<=1e12 for x in self.nodes[k].x),"状态发散")
                # All discrete updates read the same immutable sample.
                for k in self.sampled:
                    self.current=k
                    n=self.nodes[k]
                    if self.index%n.period==0:
                        n.commit(self.read(k,signals),signals[k][0],h)
            self.index+=1
            return True
        except (ArithmeticError,ValueError) as exc:
            n=self.nodes[self.current]
            raise ValueError(f"{self.current} {n.b.name} @ {t:g} s · {exc} · 检查输入、参数或缩小步长 {str(n.p)[:140]}") from exc

    def run(self,cancel=None):
        while not (cancel and cancel.is_set()) and self.tick():
            pass
        return self

    def export(self,path):
        with open(path,"w",newline="",encoding="utf-8-sig") as f:
            writer=csv.writer(f)
            writer.writerow(["time_s",*(f"{k}_{i+1}" for k,i in self.data)])
            writer.writerows(zip(self.time,*self.data.values()))
