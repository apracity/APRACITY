"""Derive the visible workbench state without starting computations."""
from controllab.core.configuration import MODELS
from controllab.ui.shell import TITLES
from controllab.ui.design_theme import PALETTE


def source(data):
    return str(data.get("name") or "当前记录")[:16] if data else "无数据"


def context(app):
    key = app.current_page
    if key == "help":
        return key, ""
    if key == "debug":
        panel = app.debug_panel
        device = panel.receiver
        state = {"connected":"已连接", "connecting":"连接中", "error":"连接异常"}.get(
            getattr(device, "status", ""), "未连接")
        port = getattr(device,"port",None) or panel.port_var.get() or "未选端口"
        baud = getattr(device,"baudrate",None) or panel.baud_var.get() or "—"
        return key, f"{port}  ·  {baud} Bd  ·  {len(panel.rows):,} 点  ·  {state}"
    if key == "signal":
        lab = app.signal_lab
        data = lab.dataset
        name = source(data)
        if data:
            times = data["t"]
            if len(times)>1 and times[-1]>times[0]:
                name += f"  ·  ≈{(len(times)-1)/(times[-1]-times[0]):.4g} Hz"
        return key, f"{name}  ·  {lab.algorithm.get()}"
    if key == "data":
        panel = app.identification
        model = MODELS.get(panel.result.stats.get("model_kind","first"),"未知模型") if panel.result else "无模型"
        method = panel.method.get().split("：")[0]
        state = "辨识中" if panel._fit_thread and panel._fit_thread.is_alive() else (
            "已辨识" if panel.result else "待辨识" if panel.dataset else "待导入")
        return key, f"{source(panel.dataset)}  ·  {method}  ·  {model}  ·  {state}"
    if key == "review":
        panel = app.review_panel
        version = "参数已确认" if panel.confirmed.get() else "参数待确认"
        if panel.deployed_config is None:
            version = "未登记参数"
        else:
            from dataclasses import asdict
            import json
            import zlib
            raw = json.dumps(asdict(panel.deployed_config),sort_keys=True).encode()
            version += f" #{zlib.crc32(raw):08X}"
        state = "已对比" if panel.result else "待对比"
        return key, f"{source(panel.record.get('source') if panel.record else None)}  ·  {version}  ·  {state}"
    analysis = app.control_tabs.select() == str(app.frequency_page)
    key = "analysis" if analysis else "sim"
    try:
        c = app.get_config()
    except (ValueError, OverflowError):
        return key, "参数待检查"
    if analysis:
        panel = app.frequency_panel
        f = panel.result.f_hz if panel.result and panel.analyzed_config == c else None
        span = f"{f[0]:.4g} – {f[-1]:.4g} Hz" if f is not None and len(f) else "待分析"
        return key, f"{MODELS[c.model]}  ·  频响与极点  ·  {span}"
    active = app._sim_waiting is not None or (app._sim_thread and not app._sim_cancel.is_set())
    state = "计算中" if active else (
        "已完成" if app.trace and c == app.last_config else "待计算")
    controller = "串级" if c.cascade else c.controller.upper()
    return key, f"{MODELS[c.model]}  ·  {controller}  ·  Ts {c.dt:.6g} s  ·  {state}"


def refresh(app):
    key, text = context(app)
    if app.active_rail != key:
        for name in (app.active_rail,key):
            if name is None:
                continue
            b = app.rail_items[name]
            active = name == key
            b.configure(bg=PALETTE["accent" if active else "nav"],
                        fg=PALETTE["ink" if active else "nav_muted"], image=b.icons[int(active)])
        app.active_rail = key
        app.page_title.configure(text=TITLES[key])
    if app.page_subtitle["text"] != text:
        app.page_subtitle.configure(text=text)
