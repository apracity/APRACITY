"""Capture and time the teaching animations in the real application window."""
import json
from pathlib import Path
import tempfile
import time
from types import SimpleNamespace
from unittest.mock import patch

import numpy as np

from controllab.app import App
from tests.test_workflow_ui import capture_window, pump


def main():
    out = Path(__file__).resolve().parents[1]/"verification"/"fourier_teaching"
    out.mkdir(parents=True, exist_ok=True)
    errors, captures, timings, interactions = [], [], [], []
    with tempfile.TemporaryDirectory(dir=out, prefix="session_") as session:
        with patch("controllab.app.data_dir", return_value=Path(session)), \
                patch.object(App, "reveal", lambda app: app.withdraw()):
            app = App()
        app.report_callback_exception = lambda kind, value, trace: errors.append(str(value))
        try:
            app.auto.set(False)
            app.cancel_simulation()
            pump(app, lambda: app._sim_thread is None and app._sim_waiting is None)
            app.show_page("signal")
            app.signal_lab.open_fourier()
            lab = app.signal_lab.fourier_lab
            original = app.signal_lab.dataset
            lab.known_frequency_example()
            for size in ("1180x760", "1460x940"):
                app.geometry(size+"+10+10")
                app.deiconify()
                app.update()
                for mode in ("synthesis", "filter", "path"):
                    lab.tabs.select(lab.panes[mode])
                    app.update()
                    lab.seek_animation(.2173)
                    app.update()
                    target = out/f"{mode}_{size}.png"
                    capture_window(app, target)
                    captures.append(str(target))
                    samples = []
                    for progress in np.linspace(0., 1., 90):
                        lab.phase = float(progress)
                        started = time.perf_counter()
                        lab.animate_frame()
                        app.update_idletasks()
                        samples.append((time.perf_counter()-started)*1000)
                    timings.append({"size": size, "mode": mode,
                                    "median_frame_ms": round(float(np.median(samples)), 2),
                                    "p95_frame_ms": round(float(np.percentile(samples, 95)), 2)})
                    if mode == "filter":
                        panel = lab.filter_panel
                        panel.method.set("陷波")
                        panel.frequency.set("6")
                        panel.quality.set("10")
                        assert panel.apply_filter(), panel.status.get()
                        lab.toggle_play()
                        assert lab.playing
                        left, top, right, bottom, xmin, xmax = panel.regions["spectrum"]
                        panel.place_filter(SimpleNamespace(x=left+(7-xmin)/(xmax-xmin)*(right-left), y=(top+bottom)/2))
                        assert not lab.playing, "Placing the filter must pause playback"
                        pump(app, lambda: panel.pending is None)
                        assert abs(panel.result.frequency-7) < 1e-6
                        lab.seek_animation(.2173)
                        app.update()
                        target = out/f"filter_notch_{size}.png"
                        capture_window(app, target)
                        captures.append(str(target))
                        panel.method.set("旁路")
                        assert panel.apply_filter()
                        np.testing.assert_array_equal(panel.result.input, panel.result.output)
                        app.update()
                        target = out/f"filter_bypass_{size}.png"
                        capture_window(app, target)
                        captures.append(str(target))
                        interactions.append({"size": size, "drag_to_hz": 7., "drag_pauses": True,
                                             "bypass_is_exact": True})
                        panel.method.set("低通")
                        panel.frequency.set("3")
                        assert panel.apply_filter()
            lab.tabs.select(lab.panes["principle"])
            lab.principle.view.set("逐项分解")
            lab.principle.stage.set(2)
            lab.principle.stage_changed()
            lab.seek_principle(.2173)
            app.update()
            target = out/"decomposition_1460x940.png"
            capture_window(app, target)
            captures.append(str(target))
            assert app.signal_lab.dataset is original, "Teaching exercises changed the source data"
            assert not errors, errors
            report = {"source": "explicitly labelled synthetic 2 Hz + 7 Hz example, not hardware",
                      "captures": captures, "timings": timings, "callback_errors": errors,
                      "filter_interactions": interactions,
                      "source_record_preserved": True}
            (out/"visual_check.json").write_text(json.dumps(report, ensure_ascii=False, indent=2), encoding="utf-8")
            print(json.dumps(report, ensure_ascii=False, indent=2))
        finally:
            app.destroy()


if __name__ == "__main__":
    main()
