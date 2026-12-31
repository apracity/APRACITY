"""Measure real navigation, layout and own-window captures in an isolated session."""
import argparse
import json
from pathlib import Path
import sys
import tempfile
import time
from unittest.mock import patch
import ctypes
import tkinter as tk

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
from tools.native_capture import capture_hwnd
from controllab.app import App
from controllab.ui.plot_widget import Plot


def measure(stage, matrix=False, scale=None, manual_only=False):
    ctypes.windll.shcore.SetProcessDpiAwareness(1)
    import win32gui
    out = ROOT / "verification" / ("refactor-" + stage)
    out.mkdir(parents=True, exist_ok=True)
    results = {"errors": [], "pages": [], "navigation_ms": [], "redraws": []}
    clock = time.perf_counter
    draws = []
    original = Plot.redraw

    def redraw(plot):
        draws.append(plot.title)
        return original(plot)

    original_init = tk.Tk.__init__

    def scaled_init(root, *args, **kwargs):
        original_init(root, *args, **kwargs)
        if scale:
            root.tk.call("tk", "scaling", 96 * scale / 7200)

    with patch.object(tk.Tk, "__init__", scaled_init), tempfile.TemporaryDirectory() as tmp, patch("controllab.app.data_dir", return_value=Path(tmp)), \
            patch("controllab.ui.debug_ui.list_ports", return_value=[]), patch.object(Plot, "redraw", redraw):
        start = clock()
        app = App()
        try:
            app.report_callback_exception = lambda k, v, tb: results["errors"].append(str(v))
            app.after_cancel(app._startup_id)
            app._startup_id = None
            app.auto.set(False)
            app.geometry("1366x768+0+0")
            app.update()
            results["startup_ms"] = round((clock()-start)*1000, 2)
            results["screen"] = [app.winfo_screenwidth(), app.winfo_screenheight()]
            results["dpi"] = app.winfo_fpixels("1i")
            app.run()
            for _ in range(0 if scale else 3):
                for page in ("signal", "data", "sim", "review", "help", "debug"):
                    draws.clear()
                    start = clock()
                    app.navigate_page(page)
                    app.update()
                    while app.host.busy and clock() - start < 5:
                        time.sleep(.002)
                        app.update()
                    assert app.current_page == page and not app.host.busy
                    results["navigation_ms"].append(round((clock()-start)*1000, 2))
                    results["redraws"].append(len(draws))
            sizes = [(1366,768), (1920,1080), (2560,1440)]
            app.wm_maxsize(4000, 3000)
            for w,h in sizes if matrix else sizes[:1]:
                app.geometry(f"{w}x{h}+0+0")
                for page in (("sim",) if manual_only else app.nav_buttons):
                    if page == "sim":
                        app.open_time_domain()
                    else:
                        app.navigate_page(page)
                    app.update()
                    start = clock()
                    while app.host.busy and clock()-start < 5:
                        time.sleep(.002)
                        app.update()
                    entry = {"requested": [w,h], "actual": [app.winfo_width(),app.winfo_height()], "page":page}
                    if page == "sim":
                        canvas = app.editor.scroll.canvas
                        entry["kd_visible"] = (app.entries["kd"].winfo_rooty()+app.entries["kd"].winfo_height()
                                               <= canvas.winfo_rooty()+canvas.winfo_height())
                        entry["plots"] = [[p.winfo_width(),p.winfo_height()] for p in (app.response_plot, app.control_plot)]
                    entry["header_fits"] = app.page_subtitle.winfo_reqwidth() <= app.page_subtitle.winfo_width()
                    if page == "sim":
                        entry["controls"] = {k: bool(app.entries[k].winfo_viewable())
                                             for k in ("kp", "ki", "kd")}
                    hwnd = win32gui.GetParent(app.winfo_id())
                    capture = capture_hwnd(hwnd, out / (f"{w}-{page}.png" if matrix else f"{page}.png"), pump=app.update, expected_title=app.title())
                    entry["capture"] = capture.reason_text()
                    results["pages"].append(entry)
                if w == 1366 and not manual_only:
                    for name, action in (("analysis",app.open_frequency),("lab",app.open_modern_lab),
                                         ("workspace",app.projects.open),("settings",app.rail_items["settings"].invoke)):
                        before = set(app.winfo_children())
                        action()
                        app.update()
                        window = next((v for v in app.winfo_children() if v not in before and isinstance(v,tk.Toplevel)),app)
                        cap = capture_hwnd(win32gui.GetParent(window.winfo_id()),out / f"{name}.png",
                                           pump=app.update,expected_title=window.title())
                        results[name] = cap.reason_text()
                        if window is not app:
                            window.destroy()
            for mode in ("zoomed", "normal"):
                app.state(mode)
                app.update()
                results[mode] = app.state()
        finally:
            app.destroy()
    (out / "measure.json").write_text(json.dumps(results, indent=2, ensure_ascii=False), encoding="utf-8")
    print(results)


if __name__ == "__main__":
    parser = argparse.ArgumentParser()
    parser.add_argument("stage")
    parser.add_argument("--matrix", action="store_true")
    parser.add_argument("--tk-percent", type=int, choices=(100, 125, 150),
                        help="simulate Tk font scaling, without changing Windows settings")
    parser.add_argument("--manual-only", action="store_true")
    args = parser.parse_args()
    measure(args.stage, args.matrix, args.tk_percent, args.manual_only)
