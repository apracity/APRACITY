"""Manual CP1 transfer with explicit capability/ACK/readback evidence."""
from __future__ import annotations

from dataclasses import asdict
from pathlib import Path
import queue
import threading
import tkinter as tk
from tkinter import filedialog, messagebox, ttk

from controllab.core.control_core import Config, export_c
from controllab.io.parameter_transfer import TransferClient, TransferError, parameter_values, preview_frames
from controllab.io.serial_transport import list_ports
from controllab.paths import resource_path


class DeploymentPanel(ttk.Frame):
    def __init__(self, parent, colors, font, get_config, on_verified=None, is_capture_active=None):
        super().__init__(parent)
        self.get_config, self.on_verified = get_config, on_verified
        self.is_capture_active = is_capture_active or (lambda: False)
        self.colors, self.font = colors, font
        self.port = tk.StringVar(value="")
        self.baud = tk.StringVar(value="115200")
        self.status = tk.StringVar(value="先在设备端集成 CP1 回调，再选择 COM；本页不会自动连接或发送。")
        self.evidence = tk.StringVar(value="尚未进行参数下发或真实回读。")
        self.events = queue.Queue()
        self.cancel_event = threading.Event()
        self.worker = None
        self.poll_job = None
        self.scheduler = self.winfo_toplevel()
        self.dead = False
        self.last_verified = None
        self.client_factory = TransferClient
        toolbar = ttk.Frame(self)
        toolbar.pack(fill="x", pady=(6, 8))
        ttk.Label(toolbar, text="设备 COM").pack(side="left")
        self.port_box = ttk.Combobox(toolbar, textvariable=self.port, width=12, state="readonly")
        self.port_box.pack(side="left", padx=5)
        ttk.Button(toolbar, text="刷新端口", command=self.refresh_ports).pack(side="left", padx=3)
        ttk.Label(toolbar, text="波特率").pack(side="left", padx=(12, 3))
        ttk.Entry(toolbar, textvariable=self.baud, width=9).pack(side="left")
        self.send_button = ttk.Button(toolbar, text="下发并回读确认", style="Accent.TButton", command=self.start)
        self.send_button.pack(side="left", padx=10)
        self.cancel_button = ttk.Button(toolbar, text="取消", command=self.cancel, state="disabled")
        self.cancel_button.pack(side="left")
        actions = ttk.Frame(self)
        actions.pack(fill="x", pady=5)
        ttk.Button(actions, text="离线查看发送帧", command=self.preview).pack(side="left")
        ttk.Button(actions, text="导出固件 SDK", command=self.export_sdk).pack(side="left", padx=6)
        ttk.Label(self, text="仅支持单环 PID。流程：读能力 → 读当前参数 → SET → ACK → GET 全字段回读匹配。",
                  wraplength=900).pack(fill="x", pady=5)
        ttk.Label(self, textvariable=self.status, foreground=colors["blue"], wraplength=900).pack(fill="x", pady=5)
        self.preview_text = tk.Text(self, height=12, wrap="word", font=("Consolas", 9),
                                    background=colors["card"], foreground=colors["ink"], state="disabled")
        self.preview_text.pack(fill="both", expand=True, pady=8)
        ttk.Label(self, textvariable=self.evidence, foreground=colors["muted"], wraplength=900).pack(fill="x", pady=5)
        ttk.Label(self, text="采集连接仍在使用时会拦截下发；不会替你断开采集。ACK 之后仍须回读匹配才登记成功。",
                  foreground=colors["muted"], wraplength=900).pack(fill="x", pady=5)
        self.bind("<Destroy>", lambda event: self.shutdown() if event.widget is self else None, add="+")

    def refresh_ports(self):
        try:
            choices = [item["device"] for item in list_ports()]
            self.port_box.configure(values=choices)
            if self.port.get() not in choices:
                self.port.set("")
            self.status.set(f"找到 {len(choices)} 个端口；请明确选择，尚未连接。")
        except Exception as exc:
            self.status.set(f"端口枚举失败：{exc}")

    def _snapshot(self):
        config = self.get_config()
        return Config.from_dict(asdict(config))

    def _show(self, text):
        self.preview_text.configure(state="normal")
        self.preview_text.delete("1.0", "end")
        self.preview_text.insert("1.0", text)
        self.preview_text.configure(state="disabled")

    def preview(self):
        try:
            frames = preview_frames(self._snapshot())
            self._show("离线示意：尚未向设备发送。版本 1 为示例，实际事务采用新版本。\n\n"+"".join(frames))
            self.status.set("已生成四条离线请求。设备必须返回能力、当前值、ACK 以及最终真实回读。")
            return frames
        except (ValueError, TypeError) as exc:
            self.status.set(f"未生成：{exc}")
            return None

    def start(self):
        if self.poll_job is not None or (self.worker is not None and self.worker.is_alive()):
            self.status.set("已有参数事务正在进行，请等待或取消。")
            return False
        try:
            if self.is_capture_active():
                raise TransferError("采集端口仍在连接或采集中，请先手动结束采集连接，再下发参数。")
            snapshot = self._snapshot()
            # Preview validates the supported controller and every firmware field
            # before creating any thread or opening a port.
            preview_frames(snapshot)
            port, baud = self.port.get(), int(self.baud.get())
            if not port:
                raise TransferError("请先刷新并明确选择一个设备 COM。")
            if not 1200 <= baud <= 3000000:
                raise TransferError("波特率应为 1200～3000000。")
        except (ValueError, TypeError) as exc:
            self.status.set(f"未开始：{exc}")
            return False
        fields = "    ".join(f"{k}={v}" for k, v in parameter_values(snapshot).items())
        if not messagebox.askyesno(
                "确认实机参数下发",
                f"将修改 {port}（{baud} baud）的 CP1 单环 PID 参数。\n\n{fields}\n\n"
                "请确认设备已处于安全调试状态，参数与固件单位一致。继续写入并回读？",
                icon="warning", default="no", parent=self):
            self.status.set("已放弃下发，未打开串口。")
            return False
        # Modal prompts pump Tk events. Recheck mutable state before opening a port.
        try:
            if (self.dead or self.is_capture_active() or self.port.get() != port
                    or int(self.baud.get()) != baud or self._snapshot() != snapshot):
                raise TransferError("设备或参数已变化，请重新核对后下发。")
        except (ValueError, TypeError) as exc:
            self.status.set(f"未开始：{exc}")
            return False
        self.cancel_event = threading.Event()
        self.last_verified = None
        self.send_button.configure(state="disabled")
        self.cancel_button.configure(state="normal")
        self.status.set("开始手动事务；读取设备能力，尚未确认任何参数更新。")
        self.evidence.set("事务进行中。只有全字段回读匹配后才登记部署参数。")

        def run():
            try:
                result = self.client_factory().deploy(port, baud, snapshot,
                    cancel_event=self.cancel_event, progress=lambda text: self.events.put(("progress", text)))
                self.events.put(("verified", result))
            except Exception as exc:
                self.events.put(("error", str(exc)))
        self.worker = threading.Thread(target=run, name="ControlLab-CP1", daemon=True)
        self.worker.start()
        self.poll_job = self.scheduler.after(50, self._poll)
        return True

    def _poll(self):
        self.poll_job = None
        if self.dead:
            return
        finished = False
        while True:
            try:
                kind, value = self.events.get_nowait()
            except queue.Empty:
                break
            if kind == "progress":
                self.status.set(value)
            elif kind == "error":
                self.status.set(value)
                self.evidence.set("本次未登记部署成功。若 SET 已发送，应再次读取设备参数核实状态。")
                finished = True
            else:
                if self.cancel_event.is_set():
                    self.status.set("事务已取消，本次回读结果未登记；请重新核对设备实际参数。")
                    self.evidence.set("取消后不触发部署成功回调。")
                    finished = True
                    continue
                self.last_verified = value
                self.status.set(f"设备版本 {value.revision} 已通过 ACK 和全字段回读匹配。")
                self.evidence.set(f"端口 {value.port} · 事务 {value.id} · 前版本 {value.previous_revision} → {value.revision}；已保存发送时参数快照。")
                self._show("设备真实回读（float32 数值允许 3×10⁻⁶ 相对误差）：\n"+
                           "\n".join(f"{key} = {number}" for key, number in value.readback.items()))
                if self.on_verified is not None:
                    try:
                        self.on_verified(value)
                    except Exception as exc:
                        self.status.set(f"设备回读已匹配，但软件登记失败：{exc}")
                finished = True
        if finished:
            self.send_button.configure(state="normal")
            self.cancel_button.configure(state="disabled")
        elif self.worker is not None:
            self.poll_job = self.scheduler.after(50, self._poll)
        else:
            self.send_button.configure(state="normal")
            self.cancel_button.configure(state="disabled")

    def cancel(self):
        self.cancel_event.set()
        self.status.set("已请求取消；等待后台释放本次事务端口，不会登记成功。")

    def export_sdk(self):
        try:
            c = self._snapshot()
            preview_frames(c)
            target = filedialog.askdirectory(title="选择固件 SDK 导出目录")
            if not target:
                return False
            directory = Path(target)/"ControlLab-PID-CP1"
            directory.mkdir(parents=True, exist_ok=True)
            names = ("control_pid.h", "control_pid.c", "clab_parameters.h", "clab_parameters.c", "clab_telemetry.h", "clab_telemetry.c", "CP1-集成说明.md")
            if any((directory/name).exists() for name in names) and not messagebox.askyesno("替换SDK", "目标目录已有SDK文件，是否替换？", parent=self):
                return False
            header, source = export_c(c)
            (directory/"control_pid.h").write_text(header, encoding="utf-8")
            (directory/"control_pid.c").write_text(source, encoding="utf-8")
            import shutil
            for name in ("clab_parameters.h", "clab_parameters.c", "clab_telemetry.h", "clab_telemetry.c"):
                shutil.copyfile(resource_path("resources", "telemetry", name), directory/name)
            shutil.copyfile(resource_path("docs", "parameter_protocol.md"), directory/"CP1-集成说明.md")
            self.status.set(f"SDK 已导出：{directory}。设备需实现原子应用和真实读取回调，文件导出不会改变设备。")
            return True
        except (ValueError, OSError, TypeError) as exc:
            self.status.set(f"SDK 未完整导出：{exc}")
            return False

    def shutdown(self):
        self.dead = True
        self.cancel_event.set()
        if self.poll_job is not None:
            self.scheduler.after_cancel(self.poll_job)
            self.poll_job = None
