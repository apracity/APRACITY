"""Bounded sidebar profiling using only this app, without persisting preferences."""
import cProfile
from contextlib import ExitStack
import hashlib
import io
import json
from pathlib import Path
import pstats
import sys
import time
from unittest.mock import patch

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
from controllab.app import App
from controllab.ui.plot_widget import Plot
from controllab.ui.frequency_plot import FrequencyPlot


def pump(app, condition=lambda: True, timeout=15):
    end = time.perf_counter()+timeout
    while True:
        app.update()
        if condition():
            return
        if time.perf_counter() > end:
            raise RuntimeError("Navigation measurement exceeded bounded timeout")
        time.sleep(.001)


def fingerprint():
    return {name: hashlib.sha256((ROOT/"data"/name).read_bytes()).hexdigest()
            if (ROOT/"data"/name).exists() else None for name in ("session.json", "adjustment_steps.json")}


def run():
    before = fingerprint()
    draws, errors, records = [], [], []
    original_plot, original_frequency = Plot.redraw, FrequencyPlot.redraw
    def instrument(original):
        def measured(widget):
            start = time.perf_counter()
            try:
                return original(widget)
            finally:
                draws.append({"widget": str(widget), "title": widget.title,
                              "elapsed_ms": (time.perf_counter()-start)*1000})
        return measured
    with ExitStack() as context:
        context.enter_context(patch('controllab.ui.debug_ui.list_ports', return_value=[]))
        hardware = context.enter_context(patch('controllab.ui.debug_ui.SerialReceiver', side_effect=AssertionError("No COM opened")))
        context.enter_context(patch.object(App, "reveal", lambda app: app.withdraw()))
        context.enter_context(patch.object(Plot, "redraw", instrument(original_plot)))
        context.enter_context(patch.object(FrequencyPlot, "redraw", instrument(original_frequency)))
        app = App()
        app.report_callback_exception = lambda kind, value, trace: errors.append(str(value))
        try:
            if app._startup_id:
                app.after_cancel(app._startup_id)
                app._startup_id = None
            app.auto.set(False)
            app.signal_lab.auto.set(False)
            app.cancel_simulation()
            app.run()
            app.geometry("1180x760")
            app.update_idletasks()  # Flush the test's queued withdrawn reveal first.
            app.deiconify()
            pump(app)
            assert app.winfo_viewable(), "The profiling window must be visible"
            profile = cProfile.Profile()
            profile.enable()
            for repetition in range(3):
                for key in app.nav_buttons:
                    draw_index = len(draws)
                    started = time.perf_counter()
                    app.show_page(key)
                    synchronous = time.perf_counter()
                    idle = []
                    app.after_idle(lambda: idle.append(time.perf_counter()))
                    pump(app, lambda: bool(idle))
                    records.append({"page": key, "repetition": repetition,
                                    "synchronous_ms": (synchronous-started)*1000,
                                    "first_idle_ms": (idle[0]-started)*1000,
                                    "update_ms": (time.perf_counter()-started)*1000,
                                    "redraws": draws[draw_index:]})
            profile.disable()
            hardware.assert_not_called()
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
    stream = io.StringIO()
    pstats.Stats(profile, stream=stream).sort_stats("cumulative").print_stats(25)
    output = {"navigation": records, "profile": stream.getvalue(), "callback_errors": errors,
              "preferences_unchanged": fingerprint() == before,
              "maximum_first_idle_ms": max(record["first_idle_ms"] for record in records)}
    target = ROOT/"verification"/"navigation_profile.json"
    target.parent.mkdir(exist_ok=True)
    target.write_text(json.dumps(output, ensure_ascii=False, indent=2), encoding="utf-8")
    print(json.dumps(output, ensure_ascii=False, indent=2))


if __name__ == "__main__":
    run()
