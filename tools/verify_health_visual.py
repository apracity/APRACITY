"""Review only this application's health UI with independently generated records."""
import copy
import ctypes
import json
import math
from contextlib import ExitStack
from pathlib import Path
from unittest.mock import patch

try:
    ctypes.windll.shcore.SetProcessDpiAwareness(1)
except (AttributeError, OSError):
    pass

from controllab.app import App, ROOT
from controllab.core.control_core import Config
from controllab.io.serial_transport import Frame
from tests.test_workflow_ui import WorkflowUITests, capture_window, pump


def main():
    output = ROOT / "verification" / "health_ui_visual"
    output.mkdir(exist_ok=True, parents=True)
    errors, findings, captures = [], [], []
    with ExitStack() as context:
        context.enter_context(patch('controllab.ui.debug_ui.list_ports', return_value=[]))
        hardware = context.enter_context(patch('controllab.ui.debug_ui.SerialReceiver', side_effect=AssertionError("No physical ports")))
        context.enter_context(patch.object(App, "load_step_preferences", return_value=False))
        app = App()
        app.report_callback_exception = lambda kind, value, tb: errors.append(f"{kind.__name__}: {value}")
        try:
            if app._startup_id:
                app.after_cancel(app._startup_id)
                app._startup_id = None
            app.auto.set(False)
            app.signal_lab.auto.set(False)
            app.set_config(Config(kp=1, ki=2, dt=.01, duration=6, limit=3))
            app.run()
            times = [i*.01 for i in range(601)]
            values = [.7+.12*math.sin(2*math.pi*8*t) for t in times]
            sequence = [((0xFFFFFF00+i+2*(i >= 250)) & 0xFFFFFFFF) for i in range(len(times))]
            app.debug_panel.rows = [Frame(seq, round(t*1000), 3., y, 1.) for seq, t, y in zip(sequence, times, values)]
            app.debug_panel.source_name = "界面验证：模拟饱和及振荡记录（未接硬件）"
            data = app.debug_panel.recording()
            app.receive_recording(data)
            app.review_panel.set_recording(data)
            app.review_panel.register_config(copy.deepcopy(app.get_config()), confirmed=True)
            app.capture_health.bandwidth.set("20")
            app.review_health.bandwidth.set("20")
            app.capture_health.start()
            app.review_health.start()
            pump(app, lambda: app.capture_health._worker is None and app.review_health._worker is None, timeout=30)
            assert app.capture_health.result is not None, app.capture_health.note.get()
            assert app.review_health.diagnosis is not None, app.review_health.note.get()
            checker = WorkflowUITests("test_01_navigation_is_ordered_single_window_and_stable")
            checker.app = app
            def capture(label, panel, page):
                app.update()
                filename = output / f"{label}_{size}.png"
                capture_window(app, filename)
                checker.check_viewport(panel, label, width, height, findings)
                captures.append({"path": str(filename), "page": page, "size": size})
            for width, height in ((1460, 940), (1180, 760)):
                size = f"{width}x{height}"
                app.geometry(size)
                app.open_capture_health()
                app.capture_health.notebook.select(0)
                capture("acquisition_timing", app.pages["debug"], "debug")
                assert app.capture_health.interval_plot.winfo_height() >= 120
                app.capture_health.notebook.select(1)
                capture("acquisition_metrics", app.pages["debug"], "debug")
                app.open_review_health()
                app.review_health.notebook.select(app.review_health.diagnosis_page)
                capture("review_diagnosis", app.pages["review"], "review")
                assert not app.review_panel.setup_panel.winfo_ismapped()
                assert app.review_health.diagnosis_text.winfo_height() >= 80
                app.review_health.notebook.select(0)
                capture("review_timing", app.pages["review"], "review")
                assert app.review_health.interval_plot.winfo_height() >= 120
                app.review_health.notebook.select(1)
                capture("review_metrics", app.pages["review"], "review")
                app.review_panel.notebook.select(0)
                capture("review_settings_return", app.pages["review"], "review")
                assert app.review_panel.setup_panel.winfo_ismapped()
            hardware.assert_not_called()
        finally:
            app._closed = True
            app.cancel_simulation()
            for attribute in ("_startup_id", "_sim_poll_id", "_usage_poll_id", "pending"):
                token = getattr(app, attribute, None)
                if token:
                    app.after_cancel(token)
            for panel in (app.capture_health, app.review_health, app.frequency_panel, app.review_panel,
                          app.tuning_panel, app.signal_lab, app.identification, app.debug_panel):
                panel.shutdown()
            app.destroy()
    report = {"captures": captures, "layout_findings": findings, "callback_errors": errors,
              "hardware": "No COM opened", "scope": "Own application HWND only"}
    (output / "visual_report.json").write_text(json.dumps(report, ensure_ascii=False, indent=2), encoding="utf-8")
    print(json.dumps({"captures": len(captures), "layout_findings": findings, "callback_errors": errors}, ensure_ascii=False))
    return not findings and not errors


if __name__ == "__main__":
    raise SystemExit(0 if main() else 1)
