"""Teaching graphs generated with the public Diagram API."""
from .domain import Diagram

LESSONS=[
    ("一阶阶跃","阶跃在 0.2 s 发生。τ=0.5 s 时，0.7 s 的输出应为终值的 63.2%。"),
    ("速度闭环","电压驱动直流电机。增加 Kp 比较上升时间，再增大参考值观察限幅。"),
    ("串级位置","外环位置误差产生速度指令，内环速度误差产生电压，分别观察两环反馈。"),
    ("噪声与低通","固定随机种子，比较测量反馈与低通输出的波动及相位滞后。"),
    ("负载扰动","2 s 增加 0.25 N·m 负载，观察转速下跌及积分作用。"),
    ("前馈与反馈","比较相同对象和 PI 参数下增加单位前馈后的跟踪响应。"),
    ("抗积分饱和","参考脉冲使执行器限幅。比较 2 s 后启用与关闭条件积分的恢复过程。"),
]


def example(index):
    m=Diagram()
    def add(kind,key,x,y=0,**params):
        m.add(kind,x,y,key,**params)
        return key

    def link(src,dst,port=0,out=0,name=""):
        m.connect(src,dst,port,out,name)
    def scope(*pairs):
        x=max(b.x for b in m.blocks.values())+225
        add("Scope","scope",x,0,channels=len(pairs))
        for i,(src,out,name) in enumerate(pairs):
            link(src,"scope",i,out,name)
    add("Step","r",0)
    if index==0:
        add("First","plant",220)
        link("r","plant")
        scope(("plant",0,"输出"),("r",0,"参考"))
    elif index in (1,2,4):
        casc=index==2
        x=430 if casc else 0
        if casc:
            add("Sum","position",205)
            add("P","outer",420,kp=3.)
            link("r","position")
            link("position","outer")
        add("Sum","err",x+205)
        add("PID","speed",x+420,kp=1.8,ki=10.,kd=.005)
        add("Motor","motor",x+640)
        if index==4: add("Step","load",x+420,145,t0=2.,value=.25)
        else: add("Constant","load",x+420,145,value=0.)
        link("outer" if casc else "r","err")
        link("err","speed")
        link("speed","motor")
        link("load","motor",1)
        link("motor","err",1,1)
        if casc:
            link("motor","position",1,2)
            m.wires[-1].bend=300.
            scope(("r",0,"目标位置"),("motor",2,"实际位置"),("outer",0,"目标速度"),("motor",1,"速度"),("speed",0,"电压"))
        else:
            scope(("r",0,"参考"),("motor",1,"转速"),("speed",0,"驱动"))
    elif index==3:
        for k,key,x in [("Sum","error",210),("PI","pi",420),("First","plant",630),("Sum","sensor",840),("Low","filter",1050)]:
            add(k,key,x)
        add("Noise","noise",630,155)
        m.blocks["sensor"].params["signs"]="++"
        for a,b in zip(("r","error","pi","plant","sensor"),("error","pi","plant","sensor","filter")):
            link(a,b)
        link("noise","sensor",1)
        link("filter","error",1)
        scope(("sensor",0,"测量"),("filter",0,"滤波"),("plant",0,"实际"))
    else:
        if index==6:
            del m.blocks["r"]
            add("Pulse","r",0,t0=.2,width=1.8,value=2.)
        for i in range(2):
            e,p,y="e"+str(i),"pi"+str(i),"y"+str(i)
            add("Sum",e,220,i*190)
            add("PI",p,430,i*190,anti=bool(i) if index==6 else True,limit=1. if index==6 else 12.)
            add("First",y,860,i*190)
            link("r",e)
            link(e,p)
            link(y,e,1)
            m.wires[-1].bend=128.+i*190
            if index==5 and i:
                add("Sum","ff",645,190,signs="++")
                link(p,"ff")
                link("r","ff",1)
                link("ff",y)
            else: link(p,y)
        scope(("r",0,"参考"),("y0",0,"基准"),("y1",0,"加前馈" if index==5 else "抗饱和"))
    return m
