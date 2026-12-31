"""C99 for a scalar, single-rate controller graph. Sources become input pins."""
from pathlib import Path

from .domain import require
from .engine import Engine

ALLOWED={"Constant","Step","Data","CSV","Sum","Gain","Limit","Unit","Accumulator",
         "DPID","Scope","Display","Logger","Product","Abs"}


def literal(number):
    return f"{float(number):.9e}f"


def generate(model):
    invalid=sorted({b.kind for b in model.blocks.values()}-ALLOWED)
    require(not invalid,"仅支持单速率离散控制图，需先离散化或移除 "+", ".join(invalid))
    e=Engine(model)
    require(all(e.nodes[k].period==1 for k in e.active),"离散 PID 周期必须等于步长")
    inputs=[k for k in e.active if not e.inputs[k]]
    outputs=[w.src for w in model.wires if not model.blocks[w.dst].outputs]
    require(inputs and outputs and "DPID" in [b.kind for b in model.blocks.values()],"需要输入源、离散 PID 和观察端口")
    names={k:f"v{i}" for i,k in enumerate(e.active)}
    init,body,updates,defs=[],[],[],[]
    for i,k in enumerate(e.active):
        n=e.nodes[k]
        p=n.p
        kind=n.k
        x=names[k]
        u=[names[j] for j,_ in e.inputs[k]]
        a=u[0] if u else ""
        def param(key):
            name=f"CL_{i}_{key.upper()}"
            defs.append(f"#define {name} ({literal(p[key])})")
            return name
        if not u:expr=f"in[{inputs.index(k)}]"
        elif kind=="Sum":expr="".join(sign+v for sign,v in zip(p["signs"],u))
        elif kind=="Product":expr=a+"*"+u[1]
        elif kind=="Abs":expr=f"fabsf({a})"
        elif kind=="Gain":expr=param("gain")+"*"+a
        elif kind=="Limit":expr=f"clip({a},{param('low')},{param('high')})"
        elif kind in ("Unit","Accumulator"):
            init.append(f"s->x[{i}]={param('x0')};")
            expr=f"s->x[{i}]"
            updates.append(expr+("=" if kind=="Unit" else "+=CL_DT*")+a+";")
        elif kind=="DPID":
            init.append(f"s->x[{i}]={param('i0')};")
            sample="-"+u[1] if p["measurement"] else a
            lim=param("limit")
            if n.direct:
                body.extend([f"float d{i}=({sample}-s->z[{i}])/{param('tf')};",
                             f"float r{i}={param('kp')}*{a}+s->x[{i}]+{param('kd')}*d{i};"])
            else:
                body.append(f"float r{i}=s->x[{i}];")
                updates.append(f"float d{i}=({sample}-s->z[{i}])/{param('tf')};")
            expr=f"clip(r{i},-{lim},{lim})"
            updates.append(f"float j{i}={param('ki')}*{a};")
            condition=f"if ((r{i}-{x})*j{i}<=0.0f) " if p["anti"] else ""
            updates.extend([condition+f"s->x[{i}]+=CL_DT*j{i};",f"s->z[{i}]+=CL_DT*d{i};"])
        else: raise ValueError(kind)
        body.append(f"float {x}={expr};")
    body.extend(f"out[{i}]={names[k]};" for i,k in enumerate(outputs))
    config=["#pragma once",f"#define CL_DT ({literal(model.dt)})",f"#define CL_N {len(names)}",
            f"#define CL_IN {len(inputs)}",f"#define CL_OUT {len(outputs)}",
            "/* input IDs: "+", ".join(inputs)+"; output IDs: "+", ".join(outputs)+" */",*defs]
    header="""#pragma once
#include "controller_config.h"
typedef struct {float x[CL_N],z[CL_N];} Controller;
void controller_init(Controller *s);
void controller_step(Controller *s,const float *in,float *out);
"""
    src=['#include "controller.h"','#include <math.h>',
         'static float clip(float x,float lo,float hi){return fmaxf(lo,fminf(hi,x));}',
         'void controller_init(Controller *s){','*s=(Controller){0};',*init,'}',
         'void controller_step(Controller *s,const float *in,float *out){',*body,*updates,'}']
    return {"controller_config.h":"\n".join(config)+"\n","controller.h":header,
            "controller.c":"\n".join(src)+"\n",
            "example.c":"""#include "controller.h"
int main(void){
    Controller a;
    float in[CL_IN]={0},out[CL_OUT];
    controller_init(&a);
    in[0]=1.0f;
    controller_step(&a,in,out);
    return 0;
}
""","CMakeLists.txt":"""cmake_minimum_required(VERSION 3.15)
project(cl_controller C)
set(CMAKE_C_STANDARD 99)
add_library(controller controller.c)
if(NOT MSVC)
  target_link_libraries(controller PUBLIC m)
endif()
add_executable(example example.c)
target_link_libraries(example PRIVATE controller)
"""}


def export_c(model,folder):
    files=generate(model)
    require(not any((Path(folder)/name).exists() for name in files),"目标已有同名文件，请选择新目录")
    for name,text in files.items():
        with (Path(folder)/name).open("x",encoding="ascii") as f:
            f.write(text)
