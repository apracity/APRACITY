"""Fast geometry/provenance check of actual App health pages. No screenshots or COM."""
import copy
import json
import math
from pathlib import Path
import sys
import time
from unittest.mock import patch

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from controllab.app import App
from controllab.core.control_core import Config
from controllab.io.serial_transport import Frame


def pump(app, condition=lambda: True, timeout=15):
    end = time.monotonic()+timeout
    while True:
        app.update()
        if condition():
            return
        if time.monotonic() > end:
            raise RuntimeError("Bounded health geometry check timed out")
        time.sleep(.005)


def run():
    errors, states = [], []
    with patch('controllab.ui.debug_ui.list_ports', return_value=[]), patch('controllab.ui.debug_ui.SerialReceiver', side_effect=AssertionError("No COM allowed")), patch.object(App, "reveal", lambda app: app.withdraw()), patch.object(App, "load_step_preferences", return_value=False):
        app = App()
    app.report_callback_exception = lambda kind, value, trace: errors.append(str(value))
    try:
        if app._startup_id:
            app.after_cancel(app._startup_id)
            app._startup_id = None
        app.auto.set(False)
        app.signal_lab.auto.set(False)
        app.set_config(Config(dt=.01))
        app.run()
        times = [i*.01 for i in range(601)]
        values = [.7+.12*math.sin(2*math.pi*8*t) for t in times]
        app.debug_panel.rows = [Frame(i, round(t*1000), 3., y, 1.) for i, (t, y) in enumerate(zip(times, values))]
        app.debug_panel.source_name = "独立时序最小窗验证"
        data = app.debug_panel.recording()
        app.receive_recording(data)
        app.review_panel.set_recording(data)
        app.review_panel.register_config(copy.deepcopy(app.get_config()), confirmed=True)
        for panel in (app.capture_health, app.review_health):
            panel.bandwidth.set("20")
            assert panel.start()
        pump(app, lambda: app.capture_health._worker is None and app.review_health._worker is None)
        initial = {id(panel): (panel.result, panel.signature()) for panel in (app.capture_health, app.review_health)}
        app.deiconify()
        for size in ("1460x940", "1180x760", "1460x940", "1180x760"):
            app.geometry(size)
            for name, panel, open_page in (("capture", app.capture_health, app.open_capture_health), ("review", app.review_health, app.open_review_health)):
                open_page()
                panel.notebook.select(0)
                pump(app)
                g = panel.interval_plot.geometry_data()
                state = {"size": size, "panel": name, "height": panel.winfo_height(), "plot_height": panel.interval_plot.winfo_height(),
                         "axis_height": g[3]-g[1], "bandwidth": panel.bandwidth.get(), "same_result": panel.result is initial[id(panel)][0],
                         "same_signature": panel.signature() == initial[id(panel)][1], "note": panel.note.get()}
                panel.notebook.select(1)
                pump(app)
                state["metrics_table_height"] = panel.table.winfo_height()
                state["metrics_detail_height"] = panel.detail_text.winfo_height()
                if panel.diagnostics:
                    panel.notebook.select(panel.diagnosis_page)
                    pump(app)
                    state["diagnosis_height"] = panel.diagnosis_text.winfo_height()
                states.append(state)
            app.debug_panel.notebook.select(0)
            pump(app)
            assert not hasattr(app, "debug_intake") or app.debug_intake.winfo_ismapped()
        output = {"states": states, "callback_errors": errors}
        path = Path(__file__).resolve().parents[1]/"verification"/"health_min_layout.json"
        path.write_text(json.dumps(output, ensure_ascii=False, indent=2), encoding="utf-8")
        print(json.dumps(output, ensure_ascii=False, indent=2))
    finally:
        # Tests must not persist the fixture's Config or adjustment preferences.
        app._closed = True
        app.cancel_simulation()
        for name in ("pending", "_startup_id", "_sim_poll_id", "_usage_poll_id"):
            token = getattr(app, name, None)
            if token is not None:
                app.after_cancel(token)
        for panel in (app.capture_health, app.review_health, app.frequency_panel, app.review_panel,
                      app.tuning_panel, app.signal_lab, app.identification, app.debug_panel):
            panel.shutdown()
        app.destroy()


if __name__ == "__main__":
    run()
