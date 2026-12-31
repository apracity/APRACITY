"""Screen transform, orthogonal wiring and editing commands."""
import copy
import tkinter as tk
from html import escape
from pathlib import Path

from .domain import Diagram, Wire
from controllab.ui.design_theme import PALETTE as P, FONT, MONO

W=144


def height(b):
    return max(76,24*max(len(b.inputs),len(b.outputs))+12)


def port(b,i,out):
    ports=b.outputs if out else b.inputs
    return b.x+W*out,b.y+height(b)*(i+1)/(len(ports)+1)


def caption(b):
    p=b.params
    if "kp" in p: return f"Kp {p['kp']:g}  Ki {p.get('ki',0):g}"
    if "num" in p: return f"{p['num']} / {p['den']}"
    if "tau" in p: return f"τ {p['tau']:g} s"
    if "wn" in p: return f"ω {p['wn']:g}  ζ {p['zeta']:g}"
    if b.kind=="Motor": return "V, T → i, ω, θ"
    if b.kind=="Sum": return "  ".join(b.inputs)
    if b.kind=="Scope": return "∿   × "+str(len(b.inputs))
    if "t" in p: return f"{len(p['t'])} 点"
    return "  ".join(f"{k} {v}" for k,v in list(p.items())[:2]) or b.kind


def route(m,w):
    a,b=m.blocks[w.src],m.blocks[w.dst]
    x,y=port(a,w.out,1)
    u,v=port(b,w.port,0)
    if u-x>W+70 and any(
        x < other.x < u and other.y < max(y,v)+8 and other.y+height(other)>min(y,v)-8
        for other in m.blocks.values()
    ):
        # Carry long feed-forward branches above intervening blocks.
        lane=w.bend if w.bend is not None else min(t.y for t in m.blocks.values())-30-19*w.port
        return [(x,y),(x+16,y),(x+16,lane),(u-16-7*w.port,lane),(u-16-7*w.port,v),(u,v)]
    if u>x+26:
        h=w.bend if w.bend is not None else (x+u)/2
        return [(x,y),(h,y),(h,v),(u,v)]
    h=w.bend if w.bend is not None else max(t.y+height(t) for t in m.blocks.values())+32+18*w.port
    return [(x,y),(x+16+7*w.out,y),(x+16+7*w.out,h),(u-16,h),(u-16,v),(u,v)]


class Board(tk.Canvas):
    def __init__(self,parent,owner):
        super().__init__(parent,bg="#f8f9f7",highlightthickness=0,width=400,height=260,takefocus=True)
        self.owner=owner
        self.model=Diagram()
        self.selected=set()
        self.line=None
        self.drag=None
        self.clip=None
        self.error=None
        self.pending_fit=None
        self.bind("<Configure>",self.on_size)
        self.bind("<Map>",self.on_size)
        self.bind("<MouseWheel>",lambda e:self.zoom(1.12 if e.delta>0 else 1/1.12,e.x,e.y))
        for i in (1,2,3):
            self.bind(f"<ButtonPress-{i}>",self.press)
            self.bind(f"<B{i}-Motion>",self.motion)
            self.bind(f"<ButtonRelease-{i}>",self.release)
        for seq,fn in [("<Delete>",self.remove),("<Control-c>",self.copy),
                       ("<Control-v>",self.paste),("f",self.fit),("<Escape>",self.clear)]:
            self.bind(seq,lambda e,f=fn:f())

    def clear(self):
        self.selected.clear()
        self.line=self.drag=None
        self.draw()
        self.owner.inspect()

    def screen(self,x,y):
        s,a,b=self.model.view
        return x*s+a,y*s+b

    def world(self,x,y):
        s,a,b=self.model.view
        return (x-a)/s,(y-b)/s

    def zoom(self,f,x=None,y=None):
        if x is None: x,y=self.winfo_width()/2,self.winfo_height()/2
        u,v=self.world(x,y)
        s=max(.2,min(3,self.model.view[0]*f))
        self.model.view=[s,x-u*s,y-v*s]
        self.draw()

    def on_size(self,event):
        if self.pending_fit is self.model:
            self.fit()
        else:
            self.draw()

    def fit(self):
        m=self.model
        if not m.blocks: return
        if not self.winfo_ismapped() or min(self.winfo_width(),self.winfo_height())<=1:
            self.pending_fit=m
            return
        self.pending_fit=None
        points=[p for w in m.wires for p in route(m,w)]
        for b in m.blocks.values():
            points.extend([(b.x-16,b.y-10),(b.x+W+16,b.y+height(b)+10)])
        x,y=zip(*points)
        w,h=self.winfo_width(),self.winfo_height()
        s=max(.2,min(1.6,(w-24)/(max(x)-min(x)),(h-24)/(max(y)-min(y))))
        m.view=[s,(w-(min(x)+max(x))*s)/2,(h-(min(y)+max(y))*s)/2]
        self.draw()

    def layout(self):
        self.owner.before()
        m=self.model
        ranks={k:0 for k,b in m.blocks.items() if not b.inputs}
        for _ in range(len(m.blocks)):
            next_layer={w.dst:ranks[w.src]+1 for w in m.wires if w.src in ranks and w.dst not in ranks}
            if not next_layer: break
            ranks.update(next_layer)
        offsets={}
        for key,b in m.blocks.items():
            rank=ranks.get(key,0)
            b.x,b.y=rank*210,offsets.get(rank,0)
            offsets[rank]=b.y+height(b)+72
        for w in m.wires: w.bend=None
        self.fit()
        self.owner.changed()

    def draw(self):
        self.delete("all")
        m=self.model
        s,a,b=m.view
        w,h=self.winfo_width(),self.winfo_height()
        pitch=20*s if s>.55 else 60*s
        for i in range(int(w/pitch)+1):
            x=a%pitch+i*pitch
            self.create_line(x,0,x,h,fill="#e8ebe8",tags="grid")
        for i in range(int(h/pitch)+1):
            y=b%pitch+i*pitch
            self.create_line(0,y,w,y,fill="#e8ebe8",tags="grid")
        used=set()
        for i,wire in enumerate(m.wires):
            pts=[self.screen(*p) for p in route(m,wire)]
            chosen=i==self.line
            color=P["blue"] if chosen else "#59665f"
            tag="line:"+str(i)
            self.create_line(*pts,width=3 if chosen else 2,fill=color,arrow="last",tags=tag)
            x,y=pts[0]
            if wire.name and (chosen or (s>1 and len(pts)==4)):
                self.create_text(x+8,y-10,text=wire.name[:18],anchor="w",fill=color,font=(FONT,-11),tags=tag)
            if (wire.src,wire.out) in used:
                self.create_oval(x+6,y-4,x+14,y+4,fill=color,outline="",tags=tag)
            used.add((wire.src,wire.out))
        for key,block in m.blocks.items():
            x,y=self.screen(block.x,block.y)
            u,v=self.screen(block.x+W,block.y+height(block))
            tag="block:"+key
            active=key in self.selected
            edge=P["third"] if self.error==key else P["ink"] if active else "#87948e"
            self.create_rectangle(x,y,u,v,fill="white",outline=edge,width=2 if active else 1,tags=tag)
            self.create_rectangle(x+1,y+1,x+5*s,y+height(block)*s-1,fill=P["accent"] if active else P["blue"],outline="",tags=tag)
            if s>.43:
                self.create_text((x+u)/2,y+22*s,text=block.name[:min(8,max(4,int(10*s)))],fill=P["ink"],font=(FONT,-max(12,int(17*s)),"bold"),tags=tag)
                text=caption(block)
                self.create_text((x+u)/2,y+50*s,text=text[:min(18,int(20*s+4))],fill=P["blue"],font=(MONO,-max(11,int(13*s))),tags=tag)
            for out,ports in enumerate((block.inputs,block.outputs)):
                for j,label in enumerate(ports):
                    px,py=self.screen(*port(block,j,out))
                    legal=not out and self.drag and self.drag[0]=="wire" and not any(
                        r.dst==key and r.port==j and i!=self.drag[3] for i,r in enumerate(m.wires))
                    radius=6 if legal else min(5,max(3,5*s))
                    self.create_oval(px-radius,py-radius,px+radius,py+radius,outline=edge,
                                     fill=P["accent"] if legal else P["ink"] if out else "white",
                                     tags=f"pin:{key}:{j}:{out}")
                    if len(ports)>1 and s>.6:
                        self.create_text(px+(-11 if out else 12)*s,py,text=label if len(label)==1 else str(j+1),
                                         font=(FONT,-int(10*s)),fill=P["ink"],tags=tag)
        self.owner.zoom_label.set(f"{s:.0%}")

    def hit(self,e):
        for item in reversed(self.find_overlapping(e.x-4,e.y-4,e.x+4,e.y+4)):
            tags=self.gettags(item)
            if tags and ":" in tags[0]:
                return tags[0].split(":")
        return ["empty"]

    def press(self,e):
        self.focus_set()
        x,y=self.world(e.x,e.y)
        m=self.model
        hit=self.hit(e)
        if e.num!=1:
            self.drag=("pan",e.x-m.view[1],e.y-m.view[2])
            return
        self.line=None
        if hit[0]=="pin":
            _,key,i,out=hit
            if int(out):
                self.drag=("wire",key,int(i),None)
            else:
                for j,w in enumerate(m.wires):
                    if w.dst==key and w.port==int(i):
                        self.drag=("wire",w.src,w.out,j)
                        break
                else:
                    self.owner.note.set("从右侧实心输出端口拖到空心输入端口")
        elif hit[0]=="block":
            key=hit[1]
            if e.state & 5: self.selected.symmetric_difference_update({key})
            elif key not in self.selected: self.selected={key}
            self.drag=("move",x,y,{k:(m.blocks[k].x,m.blocks[k].y) for k in self.selected},copy.deepcopy(m))
        elif hit[0]=="line":
            self.selected.clear()
            self.line=int(hit[1])
            self.drag=("bend",e.x,e.y,copy.deepcopy(m))
            wire=m.wires[self.line]
            self.owner.probe(wire.src,wire.out)
        else:
            self.selected.clear()
            self.drag=("box",e.x,e.y)
        self.draw()
        self.owner.inspect()

    def motion(self,e):
        if not self.drag: return
        kind,a,b,*rest=self.drag
        m=self.model
        x,y=self.world(e.x,e.y)
        if kind=="pan":
            m.view[1:]=[e.x-a,e.y-b]
        if kind=="move":
            for k,(u,v) in rest[0].items():
                m.blocks[k].x=round((x-a+u)/10)*10
                m.blocks[k].y=round((y-b+v)/10)*10
        if kind=="bend" and abs(e.x-a)+abs(e.y-b)>5:
            wire=m.wires[self.line]
            wire.bend=x if len(route(m,wire))==4 else y
        if kind in ("box","wire"):
            self.delete("ghost")
            if kind=="box":
                self.create_rectangle(a,b,e.x,e.y,dash=(4,3),outline=P["blue"],tags="ghost")
            else:
                self.create_line(*self.screen(*port(m.blocks[a],b,1)),e.x,e.y,fill=P["blue"],width=2,arrow="last",tags="ghost")
            return
        self.draw()

    def release(self,e):
        if not self.drag: return
        kind,a,b,*rest=self.drag
        self.drag=None
        m=self.model
        if kind in ("move","bend") and m!=rest[-1]:
            self.owner.before(rest[-1])
            self.owner.changed()
        elif kind=="wire":
            hit=self.hit(e)
            if hit[0]=="pin" and hit[3]=="0":
                trial=copy.deepcopy(m)
                old=trial.wires.pop(rest[0]) if rest[0] is not None else None
                try:
                    trial.connect(a,hit[1],int(hit[2]),b,old.name if old else "")
                    self.owner.before()
                    m.wires=trial.wires
                    self.owner.changed()
                except ValueError as exc:
                    self.owner.note.set(str(exc))
            else:
                self.owner.note.set("连接已取消，请拖到空心输入端口")
        elif kind=="box":
            for k,t in m.blocks.items():
                x,y=self.screen(t.x+W/2,t.y+height(t)/2)
                if min(a,e.x)<=x<=max(a,e.x) and min(b,e.y)<=y<=max(b,e.y):
                    self.selected.add(k)
        self.draw()
        self.owner.inspect()

    def remove(self):
        if self.line is None and not self.selected: return
        self.owner.before()
        m=self.model
        if self.line is not None: m.wires.pop(self.line)
        else:
            for k in self.selected: del m.blocks[k]
            m.wires=[w for w in m.wires if w.src in m.blocks and w.dst in m.blocks]
            m.probes=[p for p in m.probes if p[0] in m.blocks]
        self.clear()
        self.owner.changed()

    def copy(self):
        if self.selected:
            self.clip=(copy.deepcopy(self.model),self.selected.copy())

    def paste(self):
        if not self.clip: return
        old,keys=self.clip
        m=self.model
        self.owner.before()
        mapping={}
        for key in keys:
            b=old.blocks[key]
            new=mapping[key]=m.add(b.kind,b.x+40,b.y+100,**copy.deepcopy(b.params))
            m.blocks[new].name=b.name
            m.blocks[new].unit=b.unit
        for w in old.wires:
            if w.src in keys and w.dst in keys:
                m.connect(mapping[w.src],mapping[w.dst],w.port,w.out,w.name)
        self.selected=set(mapping.values())
        self.line=None
        self.owner.changed()
        self.owner.inspect()

    def svg(self,path):
        w,h=self.winfo_width(),self.winfo_height()
        parts=[f'<svg xmlns="http://www.w3.org/2000/svg" width="{w}" height="{h}">',
               '<defs><marker id="a" markerWidth="6" markerHeight="6" refX="5" refY="3" orient="auto"><path d="M0 0L6 3L0 6Z"/></marker></defs>']
        for item in self.find_all():
            kind=self.type(item)
            c=self.coords(item)
            x,y=c[:2]
            color=self.itemcget(item,"fill") or "none"
            if kind=="line":
                pts=" ".join(map(str,c))
                arrow='marker-end="url(#a)"' if self.itemcget(item,"arrow")=="last" else ""
                parts.append(f'<polyline points="{pts}" fill="none" stroke="{color}" {arrow}/>')
            elif kind=="text":
                text=escape(self.itemcget(item,"text"))
                size=abs(int(self.tk.splitlist(self.itemcget(item,"font"))[1]))
                parts.append(f'<text x="{x}" y="{y}" fill="{color}" font-size="{size}" text-anchor="middle" dominant-baseline="central">{text}</text>')
            else:
                u,v=c[2:]
                edge=self.itemcget(item,"outline") or "none"
                geom=f'rect x="{x}" y="{y}" width="{u-x}" height="{v-y}"' if kind=="rectangle" else f'circle cx="{(x+u)/2}" cy="{(y+v)/2}" r="{(u-x)/2}"'
                parts.append(f'<{geom} fill="{color}" stroke="{edge}"/>')
        Path(path).write_text("\n".join(parts+["</svg>"]),encoding="utf8")
