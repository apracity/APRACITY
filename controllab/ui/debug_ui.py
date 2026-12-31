from __future__ import annotations

import csv
import json
import math
import random
import shutil
import threading
import time
import tkinter as tk
from pathlib import Path
from tkinter import filedialog, messagebox, ttk

from controllab.ui.parameter_slider import NumericInput, SliderRange
from controllab.ui.cached_notebook import CachedNotebook

from controllab.io.serial_transport import ProtocolParser, SerialReceiver, encode_frame, list_ports
from controllab.io.serial_transport import encode_imu_frame
from controllab.core.channel_calibration import IMU_CHANNELS, IMU_UNITS, estimate_static_offsets
from controllab.core.sample_metadata import validate_transport_stats
from controllab.paths import resource_path


class DebugPanel(ttk.Frame):
    def __init__(self, parent, plot_class, colors, font, status, on_recording, get_analysis_target=None):
        super().__init__(parent)
        self.colors, self.font, self.status, self.on_recording = colors, font, status, on_recording
        # Optional identity callback keeps active acquisition separate from a
        # CSV/project the user explicitly loaded into the analysis workspace.
        self.get_analysis_target = get_analysis_target
        self._sync_generation = self._sync_revision = 0
        self._sync_pending = None
        self._sync_target = None
        self._sync_target_known = False
        self._last_sync_attempt = 0.
        self.receiver = self.demo_parser = None
        self.rows, self.ports = [], []
        self.active_channel = tk.StringVar(value="y")
        self.apply_calibration = tk.BooleanVar(value=False)
        self.calibration = {"offsets": {}, "reference": {}, "std": {}}
        self.calibration_start = tk.StringVar(value="0")
        self.calibration_end = tk.StringVar(value="2")
        self.calibration_expected = tk.StringVar(value="")
        self._calibration_axis = "y"
        self.calibration_note = tk.StringVar(value="CL2 保留六轴原始数据；角速度静止参考为 0，加速度必须指定含重力的静止期望值。")
        self.live_analysis = tk.BooleanVar(value=False)
        self.frozen = tk.BooleanVar(value=False)
        self.follow_live = tk.BooleanVar(value=True)
        self.live_seconds = tk.StringVar(value="10")
        self.show_reference = tk.BooleanVar(value=True)
        self.live_note = tk.StringVar(value="等待采样；实时波形独立于同步分析。")
        self.port_var = tk.StringVar()
        self.connection_kind = tk.StringVar(value="蓝牙串口 SPP")
        self.baud_var = tk.StringVar(value="115200")
        self.mode_var = tk.StringVar(value="CL1 / CRC16")
        self.connection_note = tk.StringVar(value="未连接设备。选择端口后连接；不会自动发送控制指令。")
        self.stats_note = tk.StringVar(value="0 点  /  尚未采集")
        self.audit_note = tk.StringVar(value="自检验证算法在声明条件下的计算结果；设备实测状态单独记录。")
        self._last_publish = 0
        self._last_draw_count = -1
        self.page_visible = True
        self._last_log_error = ""
        self._closed = False
        self._audit_result = None
        self._audit_running = False
        self.demo_index = 0
        self.demo_y = 0.0
        self.demo_rng = random.Random(20261022)
        toolbar = ttk.Frame(self, style="Panel.TFrame", padding=8)
        self.connection_toolbar = toolbar
        toolbar.pack(fill="x", pady=(0, 12))
        row = ttk.Frame(toolbar, style="Card.TFrame")
        self.port_settings = row
        ttk.Label(row, text="数据接入", style="Card.TLabel", font=(font, 11, "bold")).pack(side="left", padx=(0,12))
        kind = ttk.Combobox(row,textvariable=self.connection_kind,values=["蓝牙串口 SPP","串口 / USB"],state="readonly",width=15)
        kind.pack(side="left",padx=(0,8))
        kind.bind("<<ComboboxSelected>>",lambda e:self.refresh_ports())
        self.port_box=ttk.Combobox(row,textvariable=self.port_var,state="readonly",width=31)
        self.port_box.pack(side="left",padx=(0,8))
        ttk.Button(row,text="刷新",command=self.refresh_ports).pack(side="left")
        ttk.Label(row,text="波特率",style="Card.TLabel").pack(side="left",padx=(12,6))
        ttk.Combobox(row,textvariable=self.baud_var,values=[9600,19200,38400,57600,115200,230400,460800,921600],width=10).pack(side="left")
        actions=ttk.Frame(toolbar,style="Card.TFrame")
        actions.pack(fill="x")
        self.connection_actions = actions
        self.settings_toggle = ttk.Button(actions, text="端口设置", command=self.toggle_port_settings)
        self.settings_toggle.pack(side="left", padx=(0,8))
        ttk.Button(actions,text="发送至信号处理",command=lambda:self.publish(navigate=True)).pack(side="right")
        ttk.Combobox(row,textvariable=self.mode_var,values=["CL1 / CRC16","CL2 / 六轴 SI","CSV / 表头"],state="readonly",width=14).pack(side="left",padx=(0,8))
        ttk.Button(actions,text="连接",width=5,style="Accent.TButton",command=self.connect).pack(side="left",padx=(0,8))
        ttk.Button(actions,text="断开",width=5,command=self.disconnect).pack(side="left",padx=(0,8))
        ttk.Button(actions,text="模拟采集",width=8,command=self.start_demo).pack(side="left",padx=(0,12))
        view_button = ttk.Menubutton(actions, text="波形选项")
        view_button.pack(side="left")
        self.wave_options = tk.Menu(view_button, tearoff=False)
        self.wave_options.add_checkbutton(label="同步分析最近 1 万点", variable=self.live_analysis)
        self.wave_options.add_checkbutton(label="冻结波形", variable=self.frozen, command=self.refresh_live)
        view_button.configure(menu=self.wave_options)
        ttk.Label(toolbar,textvariable=self.connection_note,style="Muted.TLabel",wraplength=1000).pack(fill="x",pady=(5,0))
        self.capture_stats_label = ttk.Label(self,textvariable=self.stats_note,foreground=colors["muted"])
        self.capture_stats_label.pack(fill="x",pady=(0,10))
        notebook=CachedNotebook(self)
        self.notebook=notebook
        notebook.pack(fill="both",expand=True)
        self.compact_connection = ttk.Frame(self, style="Panel.TFrame", padding=8)
        context = ttk.Frame(self.compact_connection, style="Card.TFrame")
        context.pack(side="left", fill="x", expand=True)
        self.compact_connection_label = ttk.Label(context, textvariable=self.connection_note, style="Muted.TLabel", wraplength=650)
        self.compact_connection_label.pack(fill="x")
        ttk.Label(context, textvariable=self.stats_note, style="Muted.TLabel").pack(fill="x")
        ttk.Button(self.compact_connection, text="返回连接与波形", command=self.return_to_connection).pack(side="right", padx=(8, 0))
        self.compact_connection.bind("<Configure>", lambda e: self.compact_connection_label.configure(wraplength=max(220, e.width-180)))
        self.notebook.bind("<<NotebookTabChanged>>", self.toggle_health_layout, add="+")
        monitor, packets, protocol, audit, calibration_panel = (ttk.Frame(notebook) for _ in range(5))
        notebook.add(monitor,text="实时波形")
        notebook.add(packets,text="采集记录")
        notebook.add(protocol,text="传输协议")
        notebook.add(audit,text="算法逐项自检")
        notebook.add(calibration_panel,text="六轴与静止校准")
        monitor.rowconfigure(2,weight=3,minsize=140)
        monitor.rowconfigure(3,weight=2,minsize=120)
        monitor.columnconfigure(0,weight=1)
        live_tools = ttk.Frame(monitor)
        live_tools.grid(row=0,column=0,sticky="ew",pady=(4,6))
        ttk.Checkbutton(live_tools,text="跟随最新",variable=self.follow_live,command=self.refresh_live).pack(side="left")
        ttk.Label(live_tools,text="显示最近").pack(side="left",padx=(12,4))
        seconds = ttk.Combobox(live_tools,textvariable=self.live_seconds,values=["5","10","30","60"],state="readonly",width=4)
        seconds.pack(side="left")
        seconds.bind("<<ComboboxSelected>>",lambda event:self.refresh_live())
        ttk.Label(live_tools,text="秒（最多 3000 点）").pack(side="left",padx=(4,12))
        ttk.Checkbutton(live_tools,text="显示目标 r",variable=self.show_reference,command=self.refresh_live).pack(side="left")
        ttk.Label(live_tools,textvariable=self.live_note).pack(side="right",padx=8)
        channel_tools = ttk.Frame(monitor)
        channel_tools.grid(row=1,column=0,sticky="ew",pady=(0,5))
        ttk.Label(channel_tools,text="当前通道").pack(side="left")
        self.channel_box = ttk.Combobox(channel_tools,textvariable=self.active_channel,values=["y"],state="readonly",width=7)
        self.channel_box.pack(side="left",padx=6)
        self.channel_box.bind("<<ComboboxSelected>>", self.channel_changed)
        ttk.Checkbutton(channel_tools,text="应用已确认的静止校准",variable=self.apply_calibration,
                        command=self.channel_changed).pack(side="left",padx=8)
        ttk.Button(channel_tools,text="校准设置",command=lambda:self.notebook.select(calibration_panel)).pack(side="left",padx=8)
        ttk.Label(channel_tools,text="CL2：加速度 m/s² · 角速度 rad/s",foreground=colors["muted"]).pack(side="left")
        self.live_plot=plot_class(monitor,"设备输出与目标","设备定义单位",height=300,include_zero=False)
        self.live_plot.grid(row=2,column=0,sticky="nsew",pady=(0,10))
        self.input_plot=plot_class(monitor,"实际施加输入 u","设备定义单位",height=170)
        self.input_plot.grid(row=3,column=0,sticky="nsew")
        self.input_plot.peer = self.live_plot
        self.live_plot.peer = self.input_plot
        self.build_calibration(calibration_panel)
        export_bar=ttk.Frame(packets)
        export_bar.pack(fill="x",pady=10)
        ttk.Label(export_bar,text="显示最近 200 条已解析记录；导出保留本次全部有效采样。").pack(side="left")
        ttk.Button(export_bar,text="导出采集 CSV",command=self.export_capture).pack(side="right")
        columns=("seq","time","u","y","r")
        self.table=ttk.Treeview(packets,columns=columns,show="headings",height=12)
        for key,title in zip(columns,("序号","时间 / s","实际输入 u","测量 y","目标 r")):
            self.table.heading(key,text=title)
            self.table.column(key,width=120,anchor="e")
        self.table.pack(fill="both",expand=True)
        self.event_note=tk.Text(packets,height=4,bg=colors["card"],fg=colors["ink"],relief="flat",wrap="word",font=(font,9),state="disabled")
        self.event_note.pack(fill="x",pady=(10,0))
        protocol_bar=ttk.Frame(protocol)
        protocol_bar.pack(fill="x",pady=10)
        ttk.Label(protocol_bar,text="ASCII 逐行传输 / 默认 115200 · 8N1").pack(side="left")
        ttk.Button(protocol_bar,text="导出协议与 C 发送例程",command=self.export_protocol).pack(side="right")
        self.protocol_text=tk.Text(protocol,bg=colors["card"],fg=colors["ink"],relief="flat",wrap="word",font=(font,10),padx=18,pady=12)
        self.protocol_text.pack(fill="both",expand=True)
        self.load_protocol()
        audit_bar=ttk.Frame(audit)
        audit_bar.pack(fill="x",pady=10)
        ttk.Button(audit_bar,text="逐项运行理论核查",style="Accent.TButton",command=self.run_audit).pack(side="left")
        ttk.Label(audit_bar,textvariable=self.audit_note,wraplength=800).pack(side="left",padx=12)
        self.audit_table=ttk.Treeview(audit,columns=("name","state","checks"),show="headings")
        for key,title,width in (("name","算法",210),("state","本次结果",100),("checks","核查内容",650)):
            self.audit_table.heading(key,text=title)
            self.audit_table.column(key,width=width,anchor="w")
        self.audit_table.pack(fill="both",expand=True)
        self.audit_table.bind("<<TreeviewSelect>>",self.audit_selected)
        self.audit_detail=tk.Text(audit,height=6,bg=colors["card"],fg=colors["ink"],relief="flat",wrap="word",font=(font,9),state="disabled")
        self.audit_detail.pack(fill="x",pady=(10,0))
        self.refresh_ports()
        self.live_analysis.trace_add("write", self._live_analysis_changed)
        self._tick_id=self.after(100,self.tick)

    def build_calibration(self, parent):
        ttk.Label(parent,text="选定你确认静止的一段，再计算当前轴的测量值 − 期望值。原始六轴始终保留。",
                  wraplength=850,font=(self.font,11,"bold")).pack(fill="x",pady=12)
        axis_row=ttk.Frame(parent)
        axis_row.pack(fill="x",pady=8)
        ttk.Label(axis_row,text="校准通道").pack(side="left")
        self.calibration_channel_box=ttk.Combobox(axis_row,textvariable=self.active_channel,values=["y"],state="readonly",width=7)
        self.calibration_channel_box.pack(side="left",padx=8)
        self.calibration_channel_box.bind("<<ComboboxSelected>>",self.channel_changed)
        ttk.Button(axis_row,text="模拟六轴",command=self.start_imu_demo).pack(side="left",padx=12)
        values=ttk.Frame(parent)
        values.pack(fill="x",pady=8)
        self.calibration_time_sliders = []
        interval = SliderRange(0, 2, .001)
        for title, var in (("静止起点 / s", self.calibration_start), ("终点 / s", self.calibration_end)):
            ttk.Label(values, text=title).pack(side="left", padx=(0, 5))
            field = NumericInput(values, var, interval, width=9)
            field.pack(side="left", padx=(0, 16))
            self.calibration_time_sliders.append(field.slider)
        ttk.Label(values, text="该轴静止期望值").pack(side="left", padx=(0, 5))
        NumericInput(values, self.calibration_expected, SliderRange(-50, 50, .01), width=9).pack(
            side="left", padx=(0, 16))
        buttons=ttk.Frame(parent)
        buttons.pack(fill="x",pady=8)
        ttk.Button(buttons,text="计算并应用当前轴校准",style="Accent.TButton",command=self.calibrate_channel).pack(side="left")
        ttk.Button(buttons,text="清除当前轴校准",command=self.clear_calibration).pack(side="left",padx=10)
        ttk.Checkbutton(buttons,text="应用校准",variable=self.apply_calibration,command=self.channel_changed).pack(side="left")
        ttk.Label(parent,textvariable=self.calibration_note,wraplength=850,justify="left").pack(fill="x",pady=12)
        ttk.Label(parent,text="加速度计静止时仍受重力影响。例如已知水平姿态的 z 轴期望可能为 +9.80665 m/s²；实际正负取决于安装方向。单姿态校准只能估计该姿态下的偏差，不能替代六面标定。\n角速度的静止均值可作零偏估计，但一段记录不能证明长期无漂移。CL2 没有电机输入 u，不可把其他轴作为 u 送去辨识。",
                  wraplength=850,foreground=self.colors["muted"],justify="left").pack(fill="x",pady=10)

    def available_channels(self, rows=None):
        rows=self.rows if rows is None else rows
        return list(IMU_CHANNELS) if rows and all(frame.channels is not None for frame in rows) else ["y"]

    def selected_values(self, rows):
        available=self.available_channels(rows)
        channel=self.active_channel.get()
        if channel not in available:
            channel="gz" if "gz" in available else "y"
            self.active_channel.set(channel)
        self.channel_box.configure(values=available)
        self.calibration_channel_box.configure(values=available)
        values=[frame.channels[channel] if frame.channels is not None and channel != "y" else frame.y for frame in rows]
        offset=self.calibration["offsets"].get(channel,0.) if self.apply_calibration.get() else 0.
        return channel,[value-offset for value in values]

    def channel_changed(self, event=None):
        channel=self.active_channel.get()
        if channel != self._calibration_axis:
            self.calibration_expected.set("" if channel.startswith("a") else "0")
            self._calibration_axis=channel
        self._sync_revision += 1
        self._sync_pending=(self._sync_generation,self._sync_revision)
        self.refresh_live()

    def calibrate_channel(self):
        try:
            if self.active_channel.get() not in IMU_CHANNELS or self.available_channels() == ["y"]:
                raise ValueError("请先采集 CL2 六轴，或使用“模拟六轴”核对流程。")
            channel=self.active_channel.get()
            origin=self.rows[0].t_ms
            times=[(row.t_ms-origin)/1000 for row in self.rows]
            expected=self.calibration_expected.get().strip()
            reference={} if not expected else {channel:float(expected)}
            result=estimate_static_offsets(times,{channel:[row.channels[channel] for row in self.rows]},
                                           float(self.calibration_start.get()),float(self.calibration_end.get()),reference)
            for key in ("offsets","reference","std"):
                self.calibration[key].update(result[key])
            for key in ("interval","samples","assumption"):
                self.calibration[key]=result[key]
            self.apply_calibration.set(True)
            self.channel_changed()
            self.calibration_note.set(f"{channel}：偏差 {result['offsets'][channel]:.7g} {IMU_UNITS[channel]}，静止段标准差 {result['std'][channel]:.5g}，{result['samples']} 点。校准值 = 原始值 − 偏差；参考 {result['reference'][channel]:.7g}，原始数据未覆盖。")
            return True
        except (ValueError,TypeError) as exc:
            self.calibration_note.set("未校准："+str(exc))
            return False

    def clear_calibration(self):
        channel=self.active_channel.get()
        for key in ("offsets","reference","std"):
            self.calibration[key].pop(channel,None)
        self.channel_changed()
        self.calibration_note.set(f"已清除 {channel} 校准；原始样本保持原样。")

    def _remember_analysis_target(self):
        if self.get_analysis_target is not None:
            self._sync_target = self.get_analysis_target()
            self._sync_target_known = True

    def _live_analysis_changed(self, *_):
        if self.live_analysis.get():
            # Re-checking the box is explicit permission to resume with the
            # current target. A buffered record alone does not create new work.
            self._remember_analysis_target()
        else:
            self._sync_pending = None
            self._sync_target_known = False

    def _check_analysis_target(self):
        if not self.live_analysis.get() or self.get_analysis_target is None:
            return
        target = self.get_analysis_target()
        if self._sync_target_known and target is not self._sync_target:
            self.live_analysis.set(False)
            reason = "分析数据已被主动替换，同步分析已暂停；采集缓存保留，重新勾选后才恢复同步。"
            self.connection_note.set(reason)
            self.status.set(reason)
            self.log(reason)
        elif not self._sync_target_known:
            self._sync_target, self._sync_target_known = target, True

    def toggle_health_layout(self, event=None):
        health = getattr(self, "health_tab", None)
        compact = health is not None and self.notebook.select() == str(health)
        if compact == getattr(self, "_health_layout_compact", None):
            return
        if compact:
            self.connection_toolbar.pack_forget()
            self.capture_stats_label.pack_forget()
            self.compact_connection.pack(fill="x", pady=(0, 8), before=self.notebook)
        elif self.compact_connection.winfo_manager():
            self.compact_connection.pack_forget()
            self.connection_toolbar.pack(fill="x", pady=(0, 12), before=self.notebook)
            self.capture_stats_label.pack(fill="x", pady=(0, 10), before=self.notebook)
        self._health_layout_compact = compact

    def refresh_ports(self):
        try:
            ports=list_ports()
            self.ports=[p for p in ports if p["is_bluetooth"]] if self.connection_kind.get()=="蓝牙串口 SPP" else ports
            values=[f"{p['device']} | {p['description']}" for p in self.ports]
            self.port_box.configure(values=values)
            if self.port_var.get() not in values:
                self.port_var.set(values[0] if values else "")
            if not values:
                self.connection_note.set("未发现对应 COM 端口。蓝牙 SPP 需先在 Windows 完成配对，再刷新端口。")
        except Exception as exc:
            self.connection_note.set("读取端口失败："+str(exc))

    def reset_capture(self):
        if self.rows and not messagebox.askyesno("开始新采集","将清空当前采集缓存；需要保留时请先导出采集 CSV。继续？",parent=self):
            return False
        self.rows=[]
        self.calibration={"offsets":{},"reference":{},"std":{}}
        self.apply_calibration.set(False)
        self.active_channel.set("y")
        self._calibration_axis="y"
        self.calibration_expected.set("")
        self.calibration_note.set("新采集未使用上一份记录的校准。请重新选择确认静止的区间。")
        self.frozen.set(False)
        self.follow_live.set(True)
        self.live_note.set("等待采样；实时波形独立于同步分析。")
        self._sync_generation += 1
        self._sync_revision = 0
        self._sync_pending = None
        self._last_sync_attempt = 0.
        self._remember_analysis_target()
        self._last_draw_count=-1
        self._last_publish=0
        self.table.delete(*self.table.get_children())
        self.live_plot.set_data([])
        self.input_plot.set_data([])
        return True

    def return_to_connection(self):
        self.toggle_port_settings(True)
        self.notebook.select(0)

    def toggle_port_settings(self, show=None):
        if show is None:
            show = not self.port_settings.winfo_manager()
        if show:
            self.port_settings.pack(fill="x", pady=(8,0), after=self.connection_actions)
        else:
            self.port_settings.pack_forget()
        self.settings_toggle.configure(text="收起端口设置" if show else "端口设置")

    def connect(self):
        if getattr(self, "transfer_active", lambda: False)():
            self.connection_note.set("参数事务仍在进行，请等待回读完成后再连接采集。")
            return
        if self.receiver and self.receiver.status in ("connecting","connected"):
            self.connection_note.set("已连接或正在连接；更换端口前先断开。")
            return
        port=self.port_var.get().split(" | ",1)[0].strip()
        if not port:
            self.toggle_port_settings(True)
            self.connection_note.set("请选择一个实际 COM 端口。")
            return
        try:
            baud=int(self.baud_var.get())
            if baud not in (9600,19200,38400,57600,115200,230400,460800,921600):
                raise ValueError("请选择支持的波特率。")
            if not self.reset_capture():
                return
            self.disconnect()
            mode="cl1" if self.mode_var.get().startswith("CL1") else "cl2" if self.mode_var.get().startswith("CL2") else "csv"
            self.receiver=SerialReceiver(port,baudrate=baud,mode=mode)
            self.receiver.start()
            self.source_name=f"{self.connection_kind.get()} / {port}"
            self.connection_note.set("正在连接 "+port+"；收到有效帧后显示采样。")
            self.log("用户请求连接 "+port+f"，{baud} 8N1；只接收数据。")
        except (ValueError,OSError) as exc:
            self.connection_note.set("连接未开始："+str(exc))

    def disconnect(self):
        if self.receiver:
            self.receiver.stop()
        self.demo_parser=None
        self._sync_pending = None
        self.connection_note.set("已断开；采集缓存仍可送入分析或导出。")

    def start_demo(self):
        if not self.reset_capture():
            return
        self.disconnect()
        self.receiver=None
        self.demo_parser=ProtocolParser(mode="cl1")
        self.demo_index=0
        self.demo_y=0.0
        self.source_name="模拟开环采集 / CL1 帧"
        self.connection_note.set("模拟采集中：编码、CRC、分帧与解析均走 CL1 数据通路；不是已连接硬件。")
        self.log("开始模拟采集。")

    def start_imu_demo(self):
        if not self.reset_capture():
            return
        self.disconnect()
        self.receiver=None
        self.demo_parser=ProtocolParser(mode="cl2")
        self.demo_index=0
        self.active_channel.set("gz")
        self.source_name="六轴合成采集 / CL2 SI（非硬件实测）"
        self.connection_note.set("模拟六轴：前 2 秒静止，其后周期转动；所有通道经 CL2 编码、CRC 和解析。")
        self.log("开始六轴合成采集，未打开任何 COM。")

    def _demo_frames(self):
        raw=b""
        for _ in range(10):
            index=self.demo_index
            if self.demo_parser.mode == "cl2":
                t=index*.02
                motion=0. if t <= 2 else .5*math.sin(2*math.pi*.7*(t-2))
                raw+=encode_imu_frame(index,index*20,.03,-.02,9.84665,
                                      .01+motion,.015+.5*motion,-.02-motion)
                self.demo_index+=1
                continue
            u=1.0 if (index//200)%2 else 0.2
            decay=math.exp(-0.01/0.3)
            y=self.demo_y+self.demo_rng.gauss(0,0.012)
            raw+=encode_frame(index,index*10,u,y,1.3*u)
            # u[k] acts over [t[k], t[k+1]); y[k] is measured before it acts.
            self.demo_y=decay*self.demo_y+(1-decay)*1.3*u
            self.demo_index+=1
        return self.demo_parser.feed(raw)

    def tick(self):
        if self._closed:
            return
        frames=[]
        stats={}
        if self.receiver:
            frames=self.receiver.drain(2000)
            stats=self.receiver.stats
            state=self.receiver.status
            if state=="connected":
                age=stats.get("last_data_age_s")
                suffix="等待有效数据；检查波特率与所选协议。" if age is None else f"距上次数据 {age:.1f} s。"
                self.connection_note.set(f"已连接 {getattr(self,'source_name','端口')}；{suffix}")
            elif state=="error":
                self.connection_note.set("连接失败 / 已中断："+str(self.receiver.error))
            elif state=="disconnected":
                self.connection_note.set("设备已断开；采集缓存仍可分析或导出。" + (" " + str(self.receiver.error) if self.receiver.error else ""))
            error=stats.get("last_error")
            if error and error!=self._last_log_error:
                self.log(str(error))
                self._last_log_error=str(error)
        elif self.demo_parser:
            frames=self._demo_frames()
            stats=self.demo_parser.stats
        if frames:
            remaining=150000-len(self.rows)
            accepted = frames[:remaining]
            self.rows.extend(accepted)
            if accepted:
                self._sync_revision += 1
                self._sync_pending = (self._sync_generation, self._sync_revision)
            if len(self.rows)>=150000:
                self.disconnect()
                self.connection_note.set("达到 150000 点上限，已停止采集；请导出或开始新的记录。")
        if frames and self.rows:
            stop = max(.001, (self.rows[-1].t_ms - self.rows[0].t_ms) / 1000)
            limits = SliderRange(0, stop, .001)
            for slider in self.calibration_time_sliders:
                slider.set_limits(limits)
        if self.page_visible and len(self.rows) != self._last_draw_count and not self.frozen.get():
            self.draw_live()
            self._last_draw_count = len(self.rows)
        self.update_live_note()
        sequence_missing = stats.get("sequence_gaps", "—") if self.rows and self.rows[-1].seq_from_device else "未知"
        crc_errors = stats.get("crc_errors", "—") if self.rows and self.rows[-1].crc_verified else "未提供校验"
        self.stats_note.set(f"有效点 {len(self.rows):,}  /  CRC 错误 {crc_errors}  /  格式错误 {stats.get('malformed','—')}  /  序号缺失 {sequence_missing}  /  队列丢弃 {stats.get('queue_dropped','—')}")
        self._check_analysis_target()
        running = self.demo_parser is not None or (self.receiver is not None and self.receiver.status in ("connecting", "connected"))
        if (self.live_analysis.get() and running and self._sync_pending is not None and
                len(self.rows)>=30 and time.monotonic()-max(self._last_publish, self._last_sync_attempt)>=0.8):
            self.publish(navigate=False,live=True)
        if self._audit_result is not None:
            result,self._audit_result=self._audit_result,None
            self.display_audit(result)
        self._tick_id=self.after(100,self.tick)

    def refresh_live(self):
        """Refresh display controls immediately, including unfreeze without new data."""
        if not self.frozen.get() and self.rows:
            self.draw_live()
            self._last_draw_count = len(self.rows)
        self.update_live_note()

    def update_live_note(self):
        if not self.rows:
            return
        latest = self.rows[-1]
        channel,values=self.selected_values([latest])
        state = "画面冻结" if self.frozen.get() else "跟随最新" if self.follow_live.get() else "查看历史"
        self.live_note.set(f"{state} · 最新 {channel} {values[-1]:.6g} {IMU_UNITS.get(channel,'')}")

    def draw_live(self):
        if not self.rows:
            return
        selected=self.rows[-3000:]
        if self.follow_live.get():
            cutoff = selected[-1].t_ms - float(self.live_seconds.get()) * 1000
            selected = [frame for frame in selected if frame.t_ms >= cutoff]
            # Clear a historical zoom before setting data, so there is one draw.
            self.live_plot.view_range = self.input_plot.view_range = None
        origin=self.rows[0].t_ms
        times=[(r.t_ms-origin)/1000 for r in selected]
        channel,values=self.selected_values(selected)
        multi=channel != "y"
        self.live_plot.unit=IMU_UNITS[channel] if multi else "设备定义单位"
        label=channel+(" 校准后" if multi and self.apply_calibration.get() and channel in self.calibration["offsets"] else " 原始") if multi else "测量 y"
        lines = [(label,self.colors["blue"],times,values,False)]
        if multi and self.apply_calibration.get() and channel in self.calibration["offsets"]:
            lines.append((channel+" 原始",self.colors["orange"],times,[r.channels[channel] for r in selected],True))
        if self.show_reference.get() and not multi:
            lines.append(("目标 r",self.colors["orange"],times,[r.r for r in selected],True))
        self.live_plot.set_data(lines)
        self.input_plot.title="六轴原始角速度（CL2 不包含控制输入 u）" if multi else "实际施加输入 u"
        self.input_plot.unit="rad/s" if multi else "设备定义单位"
        if multi:
            self.input_plot.set_data([(axis,self.colors[color],times,[r.channels[axis] for r in selected],False)
                                     for axis,color in (("gx","green"),("gy","purple"),("gz","orange"))])
        else:
            self.input_plot.set_data([("输入 u",self.colors["green"],times,[r.u for r in selected],False)])
        columns=("seq","time",*IMU_CHANNELS) if multi else ("seq","time","u","y","r")
        if tuple(self.table["columns"]) != columns:
            self.table.configure(columns=columns)
            titles=("序号","时间 / s",*IMU_CHANNELS) if multi else ("序号","时间 / s","实际输入 u","测量 y","目标 r")
            for key,title in zip(columns,titles):
                self.table.heading(key,text=title)
                self.table.column(key,width=100 if multi else 120,anchor="e")
        self.table.delete(*self.table.get_children())
        for frame in self.rows[-200:]:
            values=(frame.seq,f"{(frame.t_ms-origin)/1000:.3f}",*(f"{frame.channels[k]:.6g}" for k in IMU_CHANNELS)) if multi else (frame.seq,f"{(frame.t_ms-origin)/1000:.3f}",f"{frame.u:.6g}",f"{frame.y:.6g}",f"{frame.r:.6g}")
            self.table.insert("", "end", values=values)

    def recording(self,limit=None):
        rows=self.rows[-limit:] if limit else self.rows
        if not rows:
            return None
        origin=rows[0].t_ms
        device_sequence = all(r.seq_from_device for r in rows)
        counters = validate_transport_stats(self.receiver.stats if self.receiver else self.demo_parser.stats if self.demo_parser else {})
        if not device_sequence:
            counters.pop("sequence_gaps", None)
        if not all(r.crc_verified for r in rows):
            counters.pop("crc_errors", None)
        channel,values=self.selected_values(rows)
        data={"t":[(r.t_ms-origin)/1000 for r in rows],"signal":values,
                "u":[r.u for r in rows],"r":[r.r for r in rows],"truth":None,
                "seq": [r.seq for r in rows] if device_sequence else None,
                "transport_stats": counters,
                "name":getattr(self,"source_name","采集记录")}
        if channel != "y":
            applied=json.loads(json.dumps(self.calibration)) if self.apply_calibration.get() else None
            # Live snapshots rebase t to their first retained sample. Keep the
            # calibration interval on that same time axis, even if it is now
            # before the current window and therefore has negative times.
            if applied is not None and "interval" in applied:
                shift=(origin-self.rows[0].t_ms)/1000
                applied["interval"]={key:value-shift for key,value in applied["interval"].items()}
            data.update(channels={axis:[r.channels[axis] for r in rows] for axis in IMU_CHANNELS},
                        channel_units=dict(IMU_UNITS),active_channel=channel,
                        calibration=applied,
                        u=None,r=None)
            data["name"]+=f" / {channel} / {IMU_UNITS[channel]}"+(" / 静止校准" if self.apply_calibration.get() and channel in self.calibration["offsets"] else "")
        return data

    def publish(self,navigate=False,live=False):
        if len(self.rows)<5:
            self.connection_note.set("至少采集 5 个有效点后才能送入数据处理；模型辨识需要更多样本和变化的输入。")
            return False
        data=self.recording(limit=10000 if live else None)
        generation, revision = self._sync_generation, self._sync_revision
        if live:
            self._last_sync_attempt = time.monotonic()
        try:
            self.on_recording(data,navigate=navigate,live=live)
            if (generation, revision) == self._sync_pending:
                self._sync_pending = None
            self._last_publish = time.monotonic()
            self._remember_analysis_target()
            return True
        except (ValueError, TypeError) as exc:
            self.connection_note.set("采集快照未送入分析："+str(exc))
            return False

    def export_capture(self):
        if not self.rows:
            self.connection_note.set("还没有有效采集记录。")
            return
        path=filedialog.asksaveasfilename(parent=self,defaultextension=".csv",initialfile="capture.csv",filetypes=[("采集记录","*.csv")])
        if path:
            try:
                with Path(path).open("w",encoding="utf-8-sig",newline="") as stream:
                    writer=csv.writer(stream)
                    device_sequence = all(row.seq_from_device for row in self.rows)
                    if self.available_channels() != ["y"]:
                        channel,values=self.selected_values(self.rows)
                        writer.writerow(["seq" if device_sequence else "received_row","t_ms",*IMU_CHANNELS,"active_channel","selected_signal"])
                        writer.writerows((f.seq,f.t_ms,*(f.channels[axis] for axis in IMU_CHANNELS),channel,value) for f,value in zip(self.rows,values))
                    else:
                        writer.writerow(["seq" if device_sequence else "received_row", "t_ms","u","y","r"])
                        writer.writerows((f.seq,f.t_ms,f.u,f.y,f.r) for f in self.rows)
                if self.available_channels() != ["y"]:
                    metadata={"version":1,"channel_units":dict(IMU_UNITS),"active_channel":self.active_channel.get(),
                              "calibration":self.calibration if self.apply_calibration.get() else None,
                              "calibration_presets":self.calibration,"apply_calibration":self.apply_calibration.get()}
                    try:
                        Path(path).with_suffix(".capture.json").write_text(json.dumps(metadata,ensure_ascii=False,indent=2,allow_nan=False),encoding="utf-8")
                    except (OSError,ValueError) as exc:
                        message="CSV 已写入，但未完整导出六轴元数据："+str(exc)
                        self.connection_note.set(message)
                        self.status.set(message)
                        return
                self.status.set("采集记录已导出："+path)
            except OSError as exc:
                self.connection_note.set("导出失败："+str(exc))

    def log(self,message):
        self.event_note.configure(state="normal")
        self.event_note.insert("end",message+"\n")
        if int(self.event_note.index("end-1c").split(".")[0])>100:
            self.event_note.delete("1.0","30.0")
        self.event_note.see("end")
        self.event_note.configure(state="disabled")

    def load_protocol(self):
        path=resource_path("docs", "protocol.md")
        text=path.read_text(encoding="utf-8") if path.exists() else "标准帧：CL1,seq,t_ms,u,y,r*CRC16\\n\nCRC16/CCITT-FALSE；u 是实际输入，y 是测量，r 是目标。"
        self.protocol_text.configure(state="normal")
        self.protocol_text.delete("1.0","end")
        self.protocol_text.insert("1.0",text)
        self.protocol_text.configure(state="disabled")

    def export_protocol(self):
        folder=filedialog.askdirectory(parent=self,title="导出协议和通用 C 发送例程")
        if not folder:
            return
        sources=[resource_path("docs", "protocol.md"), resource_path("resources", "telemetry", "clab_telemetry.c"),
                 resource_path("resources", "telemetry", "clab_telemetry.h")]
        try:
            if any((Path(folder)/p.name).exists() for p in sources) and not messagebox.askyesno("替换导出文件","目标目录已有同名文件，是否替换？",parent=self):
                return
            for source in sources:
                shutil.copy2(source,Path(folder)/source.name)
            self.status.set("已导出协议及 C 发送例程。")
        except OSError as exc:
            self.connection_note.set("导出失败："+str(exc))

    def run_audit(self):
        if self._audit_running:
            return
        self._audit_running=True
        self.audit_note.set("逐项验证中，界面仍可操作……")
        def work():
            try:
                from controllab.core.algorithm_audit import run_audit
                self._audit_result=run_audit()
            except Exception as exc:
                self._audit_result={"error":str(exc)}
        threading.Thread(target=work,daemon=True,name="control-algorithm-audit").start()

    def display_audit(self,result):
        self._audit_running=False
        if isinstance(result,dict) and "error" in result:
            self.audit_note.set("自检未完成："+result["error"])
            return
        records=result.get("records",[]) if isinstance(result,dict) else result
        self.audit_records=records
        self.audit_table.delete(*self.audit_table.get_children())
        for i,record in enumerate(records):
            self.audit_table.insert("","end",iid=str(i),values=(record.get("title",record.get("key","")),
                "通过" if record.get("status")=="passed" else "失败","；".join(record.get("tests",[]))))
        passed=sum(r.get("status")=="passed" for r in records)
        self.audit_note.set(f"本次 {passed}/{len(records)} 项通过。仅覆盖声明的数学条件，不等于设备实测验收。")

    def audit_selected(self,event=None):
        selected=self.audit_table.selection()
        if selected:
            record=self.audit_records[int(selected[0])]
            text=json.dumps(record,ensure_ascii=False,indent=2)
            self.audit_detail.configure(state="normal")
            self.audit_detail.delete("1.0","end")
            self.audit_detail.insert("1.0",text)
            self.audit_detail.configure(state="disabled")

    def shutdown(self):
        self._closed=True
        self.disconnect()
        self.after_cancel(self._tick_id)
