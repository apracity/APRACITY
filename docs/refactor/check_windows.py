"""Native workbench acceptance on the local desktop. Does not use real COM devices."""
from pathlib import Path
import ctypes
import json
import sys
import tempfile
import time
import tkinter as tk
from unittest.mock import patch

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT))
from controllab.app import App
from controllab.core.control_core import Config
from tests.test_workflow_ui import WorkflowUITests
from tools.native_capture import capture_hwnd


def check(scale, target):
    import win32gui
    init = tk.Tk.__init__

    def scaled(window, *args, **kwargs):
        init(window, *args, **kwargs)
        if scale:
            window.tk.call("tk", "scaling", 96*scale/7200)

    result = {"font_scale": scale or "native", "errors": [], "bounds": [], "checked": 0}
    with tempfile.TemporaryDirectory() as tmp, patch("controllab.app.data_dir", return_value=Path(tmp)), \
            patch.object(tk.Tk, "__init__", scaled), patch("controllab.ui.debug_ui.list_ports", return_value=[]), \
            patch("controllab.ui.debug_ui.SerialReceiver", side_effect=AssertionError("physical port")):
        app = App()
        app.report_callback_exception = lambda kind, exc, tb: result["errors"].append(str(exc))
        checker = WorkflowUITests()
        checker.app = app

        def button(parent, label):
            return next(w for w in checker.widgets(parent) if w.winfo_class()=="TButton"
                        and w.cget("text")==label and w.winfo_viewable())

        try:
            app.after_cancel(app._startup_id)
            app._startup_id = None
            app.auto.set(False)
            app.wm_maxsize(4000,3000)
            app.set_config(Config())
            app.run()
            for w,h in ((1366,768),(1536,864),(1920,1080),(2560,1440)):
                app.geometry(f"{w}x{h}+0+0")
                for page in app.nav_buttons:
                    app.show_page(page)
                    app.update()
                    checker.check_viewport(app.pages[page],page,w,h,result["bounds"])
                    result["checked"] += 1
                    if page == "sim":
                        button(app.manual_page, "运行仿真")
                        canvas = app.editor.scroll.canvas
                        for key in ("kp","ki","kd"):
                            entry = app.entries[key]
                            assert entry.winfo_viewable()
                            assert canvas.winfo_rooty() <= entry.winfo_rooty()
                            assert entry.winfo_rooty()+entry.winfo_height() <= canvas.winfo_rooty()+canvas.winfo_height()
            if not scale:
                app.geometry("1366x768+0+0")
                app.open_time_domain()
                app.update()
                original = app.response_plot
                for label in ("导航","参数栏"):
                    for _ in range(2):
                        button(app, label).invoke()
                        app.update()
                    assert app.response_plot is original
                app.auto.set(True)
                generation = app._sim_generation
                for index in range(100):
                    app.editor.sliders["kp"]._slide(.20+index/2000)
                deadline = time.monotonic()+20
                while time.monotonic()<deadline and (app.pending or app._sim_thread):
                    app.update()
                    time.sleep(.005)
                result["jobs_for_100_changes"] = app._sim_generation-generation
                assert app.last_config == app.get_config()
                app.auto.set(False)
                for gain in (1.2,1.6):
                    app.set_config(Config(kp=gain))
                    app.run()
                    app.projects.save_run("PI  /  Kp = "+str(gain))
                app.set_config(Config(kp=2.0))
                app.run()
                keys = [r["id"] for r in app.workspace.records]
                app.projects.compare(keys)
                app.update()
                for name in ("comparison","history","expanded"):
                    window = app
                    if name == "history":
                        app.projects.open()
                        app.update()
                        window = app.grab_current()
                        tree = next(c for c in checker.widgets(window) if c.winfo_class()=="Treeview")
                        tree.selection_set(keys)
                    if name == "expanded":
                        original.expand()
                        window = next(c for c in original.winfo_children() if isinstance(c,tk.Toplevel))
                    app.update()
                    hwnd = win32gui.GetParent(window.winfo_id())
                    cap = capture_hwnd(hwnd, target/(name+".png"), pump=app.update, expected_title=window.title())
                    result[name] = cap.reason_text()
                    if window is not app:
                        window.destroy()
                        app.update()
                assert len(original.series) == 4
        finally:
            app.destroy()
    return result


if __name__ == "__main__":
    ctypes.windll.shcore.SetProcessDpiAwareness(1)
    target = ROOT/"verification"/"refactor-acceptance"
    target.mkdir(exist_ok=True,parents=True)
    for scale in (None,100,125):
        report = check(scale,target)
        (target/f"{scale or 'native'}.json").write_text(json.dumps(report,ensure_ascii=False,indent=2),encoding="utf-8")
        print(scale,report["checked"],len(report["bounds"]),report["errors"],flush=True)
