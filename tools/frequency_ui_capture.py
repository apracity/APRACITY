"""Capture only this application's HWND and inspect its actual minimum-size page."""
import json
from pathlib import Path
import sys
import time
from unittest.mock import patch

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from controllab.app import App
from controllab.core.control_core import Config
from tests.test_workflow_ui import capture_window


def pump(app, predicate, timeout=15):
    end = time.monotonic()+timeout
    while True:
        app.update()
        if predicate():
            return
        if time.monotonic() > end:
            raise RuntimeError("Bounded UI operation timed out")
        time.sleep(.01)


def run():
    out = Path(__file__).resolve().parents[1]/"verification"/"frequency_ui"
    out.mkdir(exist_ok=True)
    errors, findings = [], []
    with patch('controllab.ui.debug_ui.list_ports', return_value=[]), patch('controllab.ui.debug_ui.SerialReceiver', side_effect=AssertionError("No physical hardware allowed")), patch.object(App, "reveal", lambda app: app.withdraw()):
        app = App()
    app.report_callback_exception = lambda kind, value, trace: errors.append(str(value))
    try:
        pump(app, lambda: app.trace is not None)
        app.auto.set(False)
        app.cancel_simulation()
        pump(app, lambda: app._sim_thread is None and app._sim_waiting is None)
        app.geometry("1180x760")
        app.deiconify()
        app.open_frequency()
        panel = app.frequency_panel
        assert panel.start()
        pump(app, lambda: panel._worker is None)
        assert panel.result is not None
        layouts = []
        for key, page in panel.plot_pages.items():
            panel.tabs.select(page)
            app.update()
            capture_window(app, out/(key+"_1180x760.png"))
            plot = panel.plots[key]
            g = plot.geometry_data()
            layouts.append({"tab": key, "panel": [panel.winfo_width(), panel.winfo_height()], "plot": [plot.winfo_width(), plot.winfo_height()], "axes": list(g[:4])})
            if plot.winfo_height() < 170:
                findings.append(f"{key}: actual plot height {plot.winfo_height()} < supported 170px")
        panel.tabs.select(panel.tabs.tabs()[-1])
        app.update()
        capture_window(app, out/"details_1180x760.png")
        panel.details_canvas.yview_moveto(1.)
        app.update()
        capture_window(app, out/"details_bottom_1180x760.png")
        for key, card in panel.metric_cards.items():
            if card.winfo_x()+card.winfo_width() > panel.winfo_width():
                findings.append(key+" metric card clips right edge")
        data = {"layouts": layouts, "callback_errors": errors, "findings": findings}
        (out/"layout.json").write_text(json.dumps(data, indent=2), encoding="utf-8")
        print(json.dumps(data, indent=2))
    finally:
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
