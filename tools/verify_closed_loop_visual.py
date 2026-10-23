"""Capture only the laboratory HWND, using synthetic records and mock ports."""
import copy
import ctypes
import json
from contextlib import ExitStack
from dataclasses import asdict
from pathlib import Path
import time
from unittest.mock import patch

try:
    ctypes.windll.shcore.SetProcessDpiAwareness(1)
except (AttributeError, OSError):
    pass

from controllab.app import App, ROOT
from controllab.core.control_core import Config
from controllab.core.data_analysis import ALGORITHMS
from controllab.io.serial_transport import Frame
from tests.test_response_review import refinement_fixture
from tests.test_workflow_ui import capture_window


OUT = ROOT / "verification" / "closed_loop_ui"
OUT.mkdir(parents=True, exist_ok=True)


def pump(app, condition, timeout=45):
    deadline = time.monotonic() + timeout
    while True:
        app.update()
        if condition():
            return
        if time.monotonic() > deadline:
            raise AssertionError("Bounded screenshot setup timed out")
        time.sleep(.005)


def main():
    errors, report, app = [], {"screenshots": [], "checks": []}, None
    with ExitStack() as patches:
        patches.enter_context(patch('controllab.ui.debug_ui.list_ports', return_value=[{
            "device": "SIM_ONLY", "description": "界面核查占位 / 非硬件", "is_bluetooth": True}]))
        hardware = patches.enter_context(patch('controllab.ui.debug_ui.SerialReceiver', side_effect=AssertionError("No hardware opens")))
        patches.enter_context(patch('controllab.io.serial_transport.SerialReceiver', side_effect=AssertionError("No hardware opens")))
        patches.enter_context(patch.object(App, "load_step_preferences", return_value=False))
        patches.enter_context(patch('controllab.app.messagebox.showerror', side_effect=lambda *args, **kwargs: errors.append(str(args))))
        try:
            app = App()
            app.report_callback_exception = lambda kind, value, tb: errors.append(f"{kind.__name__}: {value}")
            if app._startup_id:
                app.after_cancel(app._startup_id)
                app._startup_id = None
            app.auto.set(False)
            app.signal_lab.auto.set(False)
            app.set_config(Config())
            assert app.run()

            app.identification.load_demo()
            assert app.identification.fit(background=True)
            pump(app, lambda: app.identification._fit_thread is None)
            assert app.identification.result is not None, app.identification.note.get()
            report["automatic_identification"] = {
                "model": app.identification.result.model_kind,
                "transferable": app.identification.result.transferable,
                "candidate_count": len(app.identification.result.candidates)}

            config, record = refinement_fixture()
            app.set_config(copy.deepcopy(config))
            assert app.run()
            app.signal_lab.algorithm.set(ALGORITHMS["lowpass"])
            app.signal_lab.set_data(record["t"], record["y"], u=record["u"], r=record["r"],
                                    name="界面核查：独立生成闭环记录（非硬件）")
            app.review_panel.use_current_recording()
            app.review_panel.register_config(config, offset=.3, confirmed=True)
            assert app.review_panel.start("refine")
            pump(app, lambda: app.review_panel._worker is None, timeout=60)
            assert app.review_panel.result is not None, app.review_panel.note.get()
            report["review"] = {"has_refinement": app.review_panel.refinement is not None,
                                "status": None if app.review_panel.refinement is None else app.review_panel.refinement.status}
            app.debug_panel.rows = [Frame(i, round(t*1000), record["u"][i], record["y"][i], record["r"][i])
                                    for i, t in enumerate(record["t"])]
            app.debug_panel.source_name = "界面核查：独立生成记录（非硬件）"
            app.debug_panel.connection_note.set("界面核查使用独立生成记录；未连接硬件、未打开 COM 端口。")
            app.debug_panel.draw_live()

            def geometry(widget):
                return {"x": widget.winfo_rootx()-app.winfo_rootx(), "y": widget.winfo_rooty()-app.winfo_rooty(),
                        "width": widget.winfo_width(), "height": widget.winfo_height(),
                        "mapped": bool(widget.winfo_ismapped())}

            def capture(label, size):
                app.update()
                app.update_idletasks()
                path = OUT / f"{size}_{label}.png"
                capture_window(app, path)
                report["screenshots"].append({"path": str(path), "requested": size,
                    "client_geometry": app.winfo_geometry(), "page": app.current_page,
                    "status": geometry(app.statusbar), "page_frame": geometry(app.pages[app.current_page])})
                print(path.name, flush=True)

            for width, height in ((1460, 940), (1180, 760)):
                size = f"{width}x{height}"
                app.geometry(f"{size}+30+30")
                app.deiconify()
                app.update()
                for page in ("debug", "signal", "data", "sim", "review", "help"):
                    app.show_page(page)
                    if page == "data":
                        app.identification.notebook.select(0)
                    elif page == "sim":
                        app.control_tabs.select(app.manual_page)
                    elif page == "review":
                        app.review_panel.notebook.select(0)
                    elif page == "help":
                        app.usage_guide.overview("overview")
                    capture(page, size)
                app.show_page("data")
                app.identification.notebook.select(1)
                capture("data_candidates", size)
                app.show_page("review")
                for index, label in ((1, "review_control"), (2, "review_error"), (3, "review_details")):
                    app.review_panel.notebook.select(index)
                    capture(label, size)
            # Restoring defaults must retain the captured record; undo must
            # restore the configuration and the independent registration.
            original_config = asdict(app.get_config())
            original_record = copy.deepcopy(app.review_panel.record)
            registered = asdict(app.review_panel.deployed_config)
            app.show_page("review")
            app.reset_defaults("current")
            assert app.review_panel.record == original_record
            assert app.review_panel.deployed_config is None
            assert app.undo_reset()
            pump(app, lambda: app._sim_thread is None and app._sim_waiting is None)
            assert asdict(app.get_config()) == original_config
            assert asdict(app.review_panel.deployed_config) == registered
            assert app.review_panel.record == original_record
            report["checks"].append("Review defaults and undo retain record and restore registered config")
            hardware.assert_not_called()
            report["checks"].append("No physical serial ports opened")
            assert not errors, errors
        finally:
            report["callback_errors"] = errors
            (OUT / "visual_report.json").write_text(json.dumps(report, ensure_ascii=False, indent=2), encoding="utf-8")
            if app is not None:
                app._closed = True
                app.cancel_simulation()
                for name in ("pending", "_startup_id", "_sim_poll_id", "_usage_poll_id"):
                    token = getattr(app, name, None)
                    if token is not None:
                        app.after_cancel(token)
                for panel in (app.review_panel, app.tuning_panel, app.signal_lab, app.identification, app.debug_panel):
                    panel.shutdown()
                app.destroy()
    print(json.dumps({"captures": len(report["screenshots"]), "checks": report["checks"], "errors": errors}), flush=True)


if __name__ == "__main__":
    main()
