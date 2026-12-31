"""Native project history and comparison commands."""
from __future__ import annotations

from dataclasses import asdict
from datetime import datetime
import json
from pathlib import Path
import tkinter as tk
from tkinter import messagebox, simpledialog, ttk

from controllab.application.workspace import (
    CONTROLLER, PLANT, METRICS, apply_part, incompatibilities, model_signature, performance,
)
from controllab.core.control_core import Config, Trace, MODELS, CONTROLLERS
from controllab.core.data_analysis import ALGORITHMS
from controllab.io.experiment_state import load_project
from controllab.ui.design_theme import PALETTE


class WorkspaceActions:
    def __init__(self, app, preferences):
        self.app = app
        self.path = None
        self.unsaved = False
        self.preferences = preferences / "recent_projects.json"
        self.title = tk.StringVar(app, "未命名实验")
        try:
            paths = json.loads(self.preferences.read_text(encoding="utf-8"))
            self.recent = [p for p in paths if isinstance(p, str) and p][:6] if isinstance(paths, list) else []
        except (OSError, ValueError):
            self.recent = []

    def remember(self, path):
        self.unsaved = False
        self.path = Path(path)
        self.title.set(self.path.name.removesuffix(".clab.json"))
        self.recent = [str(path), *[p for p in self.recent if p != str(path)]][:6]
        try:
            self.preferences.parent.mkdir(parents=True, exist_ok=True)
            temp = self.preferences.with_suffix(".tmp")
            temp.write_text(json.dumps(self.recent, ensure_ascii=False), encoding="utf-8")
            temp.replace(self.preferences)
        except OSError:
            self.app.status.set("项目操作已完成，最近文件列表未写入。")

    def populate(self, menu):
        menu.delete(0, "end")
        menu.add_command(label="新建实验", command=self.new)
        menu.add_command(label="打开实验…", command=self.app.open_experiment)
        menu.add_command(label="保存实验为…    Ctrl+S", command=self.app.save_experiment)
        menu.add_separator()
        menu.add_command(label="保存当前数据集…", command=self.save_data)
        menu.add_command(label="资源与历史对比…", command=self.open)
        from controllab.diagram.workbench import open_diagram
        menu.add_command(label="控制框图工作台…",command=lambda:open_diagram(self.app))
        menu.add_command(label="运行开环辨识示例", command=self.app.run_guided_example)
        for i, path in enumerate(self.recent):
            if i == 0:
                menu.add_separator()
            menu.add_command(label=f"{i+1}  {Path(path).name}  ·  {Path(path).parent}",
                             command=lambda p=path: self.load(p))

    def may_leave(self) -> bool:
        if not self.unsaved:
            return True
        answer = messagebox.askyesnocancel(
            "尚有未写盘的工作空间记录", "保存新加入的数据集和仿真方案后再继续？",
            detail="选择“否”将放弃未保存的记录。", default="cancel", parent=self.app)
        if answer is None:
            return False
        return self.app.save_experiment() if answer else True

    def new(self):
        if not self.may_leave():
            return
        if not messagebox.askyesno("新建实验", "清空当前工作区？未保存的实验和方案将丢失。",
                                   default="no", parent=self.app):
            return
        if not self.app.guarded(lambda: self.app.restore_experiment({"version": 1, "config": asdict(Config())})):
            return
        self.path = None
        self.unsaved = False
        self.title.set("未命名实验")
        self.app.open_time_domain()

    def load(self, path):
        if self.may_leave() and self.app.guarded(lambda: self.app.restore_experiment(load_project(path))):
            self.app.status.set("项目已恢复，辨识结果请重新验证。")
            self.remember(path)

    def save_run(self, name=None):
        app = self.app
        if not app.ensure_trace():
            return
        if name is None:
            name = simpledialog.askstring("保存方案", "方案名称", parent=app,
                                          initialvalue=f"方案 {len(app.workspace.records)+1}")
        if name and app.ensure_trace() and app.guarded(lambda: app.workspace.save_run(
                name, app.last_config, app.trace, app.model_context, app._model_offset)):
            self.unsaved = True
            app.status.set("方案已加入工作空间，按 Ctrl+S 保存整个实验。")

    def save_data(self, name=None):
        app, lab = self.app, self.app.signal_lab
        if lab.dataset is None:
            app.status.set("请先导入或采集数据。")
            return
        if name is None:
            name = simpledialog.askstring("保留数据集", "数据集名称", parent=app,
                                          initialvalue=lab.dataset["name"][:120])
        if name and lab.apply() and app.guarded(lambda: app.workspace.save_dataset(
                name, lab.dataset, lab.key(), lab.current_params(), lab.result.processed)):
            self.unsaved = True
            app.status.set("已保留原始数据、处理结果与滤波参数。按 Ctrl+S 保存实验。")

    def restore(self, item, part=None):
        app = self.app
        if item["kind"] == "data":
            if part:
                raise ValueError("请先选择仿真方案。")
            lab = app.signal_lab
            lab._parameter_cache[item["algorithm"]] = item["params"].copy()
            lab.algorithm.set(ALGORITHMS[item["algorithm"]])
            app.receive_recording(item["dataset"], navigate=True)
            app.identification.clear()
            app.status.set("已恢复原始记录并按所存配置重新处理。")
            return
        config = Config.from_dict(item["config"])
        if part:
            config = apply_part(app.get_config(), config, part)
        app.cancel_simulation()
        app.set_config(config)
        if part != CONTROLLER:
            app.model_context = "" if item["source"] == "本地仿真" else item["source"]
            app._model_offset = item["offset"]
            app._identified_signature = model_signature(config) if app.model_context else None
        app.open_time_domain()
        if part:
            app.run(background=True)
        else:
            app.apply_simulation(config, Trace(**item["trace"]))
            app.status.set("已恢复历史快照，未写入设备。" + app.comparison_warning)

    def compare(self, keys):
        app = self.app
        if not app.ensure_trace():
            return False
        app.workspace.compare(app.last_config, keys)
        app.status.set("正在叠加历史方案：" + "、".join(app.workspace.by_id(k)["name"] for k in keys))
        app.baseline = None
        app.open_time_domain()
        app.draw_simulation()
        return True

    def open(self):
        app = self.app
        win = tk.Toplevel(app)
        win.transient(app)
        win.title("工作空间  /  实验资源与方案对比")
        win.geometry("1060x620")
        win.minsize(820, 460)
        pane = ttk.Frame(win, padding=12)
        pane.pack(fill="both", expand=True)
        ttk.Label(pane, text="单选恢复方案   /   Ctrl 多选对比，最多三条曲线   /   模型变化后标记旧结果",
                  foreground=PALETTE["muted"]).pack(anchor="w")
        table = ttk.Treeview(pane, columns=("name","source","time","state"), show="headings", height=5)
        for key, label, width in zip(table["columns"], ("名称","对象 / 处理方法","保存时间","状态"), (210,290,185,165)):
            table.heading(key, text=label)
            table.column(key, width=width)
        scroll = ttk.Scrollbar(pane, command=table.yview)
        table.configure(yscrollcommand=scroll.set)
        scroll.pack(side="right", fill="y")
        table.pack(fill="both", expand=True, pady=8)
        try:
            current = app.get_config()
        except ValueError:
            current = None
        for item in reversed(app.workspace.records):
            if item["kind"] == "run":
                c = Config.from_dict(item["config"])
                description = MODELS[c.model]+" / "+CONTROLLERS[c.controller]
                state = "编辑值无效" if not current else (
                    "旧结果 · 对象变化" if model_signature(c) != model_signature(current) else "同一对象")
            else:
                description, state = ALGORITHMS[item["algorithm"]], "原始 + 处理后"
            table.insert("", "end", iid=item["id"], values=(item["name"], description,
                         datetime.fromisoformat(item["created"]).astimezone().strftime("%Y-%m-%d %H:%M"), state))
        buttons = ttk.Frame(pane)
        buttons.pack(fill="x")
        detail_frame = ttk.Frame(pane)
        detail_frame.pack(fill="both", expand=True, pady=(8,0))
        detail = tk.Text(detail_frame, height=10, wrap="word", relief="flat", padx=8, pady=8,
                         bg=PALETTE["card"], fg=PALETTE["ink"], font=("Microsoft YaHei UI", 10))
        detail_scroll = ttk.Scrollbar(detail_frame, command=detail.yview)
        detail.configure(yscrollcommand=detail_scroll.set)
        detail_scroll.pack(side="right", fill="y")
        detail.pack(side="left", fill="both", expand=True)

        def describe(event=None):
            lines = []
            active = current and app.trace and current == app.last_config
            base = performance(current, app.trace) if active else {}
            for key in table.selection()[:3]:
                item = app.workspace.by_id(key)
                lines.append(item["name"]+"  ·  "+item["source"])
                if item["kind"] == "data":
                    lines.append(f'{len(item["processed"])} 点   {item["params"]}   {item["units"]}')
                    continue
                c = Config.from_dict(item["config"])
                changed = incompatibilities(current, c, item["units"]) if active else ["当前仿真待更新"]
                lines.append("工况不同或不可比较："+"、".join(changed) if changed else "括号内为历史值减当前值")
                values = performance(c, Trace(**item["trace"]))
                parts = []
                for k, label in METRICS.items():
                    value = values[k]
                    text = "不适用或窗口不足" if value is None else f"{value:.5g}"
                    if not changed and base[k] is not None and value is not None:
                        text += f" ({value-base[k]:+.4g})"
                    parts.append(label+" "+text)
                lines.extend(["    ".join(parts), "   ".join(f"{k}={v}" for k,v in item["config"].items()), ""])
            detail.configure(state="normal")
            detail.delete("1.0", "end")
            detail.insert("1.0", "\n".join(lines) or "可在控制调试中保存方案，或从实验文件菜单保存当前数据集。")
            detail.configure(state="disabled")

        def act(part):
            keys = list(table.selection())
            try:
                if part == "compare" and keys:
                    if not self.compare(keys):
                        return
                elif len(keys) == 1:
                    self.restore(app.workspace.by_id(keys[0]), part)
                else:
                    raise ValueError("请选择对应记录。恢复操作只接受一项。")
            except ValueError as exc:
                messagebox.showwarning("无法应用", str(exc), parent=win)
                return
            win.destroy()

        for label, part in (("恢复记录", None), ("仅用控制器", CONTROLLER), ("仅用对象", PLANT), ("叠加对比", "compare")):
            ttk.Button(buttons, text=label, command=lambda p=part: act(p)).pack(side="left", padx=4)
        table.bind("<<TreeviewSelect>>", describe)
        table.bind("<Double-1>", lambda e: act(None))
        describe()
        win.grab_set()
