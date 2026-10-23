"""Own-HWND paint observations, including 20k samples and simulated acquisition.

Only aggregate color/paint timings are saved. User preferences are never saved.
"""
from collections import Counter
from contextlib import ExitStack
import hashlib
import json
import math
from pathlib import Path
import sys
import time
from unittest.mock import patch

import win32gui
import win32ui
from PIL import Image

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
from controllab.app import App


def hashes():
    return {name: hashlib.sha256((ROOT/"data"/name).read_bytes()).hexdigest()
            if (ROOT/"data"/name).exists() else None for name in ("session.json", "adjustment_steps.json")}


def sample_host(app):
    hwnd = win32gui.GetParent(app.winfo_id())
    assert win32gui.GetWindowText(hwnd) == "经典控制实验室"
    assert hwnd != win32gui.GetDesktopWindow()
    left, top, right, bottom = win32gui.GetWindowRect(hwnd)
    x, y = app.host.winfo_rootx()-left, app.host.winfo_rooty()-top
    width, height = app.host.winfo_width(), app.host.winfo_height()
    assert 0 <= x < x+width <= right-left and 0 <= y < y+height <= bottom-top
    dc = win32gui.GetWindowDC(hwnd)
    source = win32ui.CreateDCFromHandle(dc)
    memory = source.CreateCompatibleDC()
    bitmap = win32ui.CreateBitmap()
    bitmap.CreateCompatibleBitmap(source, 96, 64)
    memory.SelectObject(bitmap)
    try:
        memory.StretchBlt((0, 0), (96, 64), source, (x, y), (width, height), 0x00CC0020)
        image = Image.frombuffer("RGB", (96, 64), bitmap.GetBitmapBits(True), "raw", "BGRX", 0, 1)
        colors = Counter(image.getdata())
        dominant = colors.most_common(1)[0][1]/(96*64)
        white = sum(count for rgb, count in colors.items() if min(rgb) >= 245)/(96*64)
        return {"dominant_fraction": dominant, "white_fraction": white,
                "image_hash": hashlib.sha256(image.tobytes()).hexdigest(),
                "blank_candidate": dominant > .97 or white > .97}
    finally:
        win32gui.DeleteObject(bitmap.GetHandle())
        memory.DeleteDC()
        source.DeleteDC()
        win32gui.ReleaseDC(hwnd, dc)


def run():
    before = hashes()
    errors, records, exposes = [], [], []
    with ExitStack() as context:
        context.enter_context(patch('controllab.ui.debug_ui.list_ports', return_value=[]))
        hardware = context.enter_context(patch('controllab.ui.debug_ui.SerialReceiver', side_effect=AssertionError("No COM allowed")))
        context.enter_context(patch.object(App, "reveal", lambda app: app.withdraw()))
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
            t = [i*.01 for i in range(20000)]
            values = [math.sin(2*math.pi*.7*x)+.1*math.sin(2*math.pi*12*x) for x in t]
            app.signal_lab.set_data(t, values, name="20k 点绘制压力验证")
            app.debug_panel.start_demo()
            app.geometry("1180x760")
            app.update_idletasks()  # Execute the patched reveal while still hidden.
            app.deiconify()
            app.lift()
            app.update()
            assert app.winfo_viewable(), "Paint profiling requires a visible window"
            app.bind_all("<Expose>", lambda event: exposes.append((time.perf_counter(), str(event.widget))), add="+")
            sidebar = [("sidebar/"+key, lambda page=key: app.show_page(page)) for key in app.nav_buttons]
            def notebook_action(page, notebook, tab):
                return lambda: (app.show_page(page), notebook.select(tab))
            inner = [("control/"+label, notebook_action("sim", app.control_tabs, tab)) for label, tab in
                     (("manual", app.manual_page), ("tuning", app.tuning_page), ("frequency", app.frequency_page))]
            inner += [("debug/"+label, notebook_action("debug", app.debug_panel.notebook, tab)) for label, tab in
                      (("waveform", 0), ("packets", 1), ("health", app.capture_health_page))]
            inner += [("review/"+label, notebook_action("review", app.review_panel.notebook, tab)) for label, tab in
                      (("response", 0), ("health", app.review_health_page))]
            for repetition, targets in ((0, sidebar), (1, sidebar), (2, inner)):
                for key, navigate in targets:
                    start = time.perf_counter()
                    index = len(exposes)
                    navigate()
                    observations = []
                    last = start
                    maximum_gap = 0.
                    # Includes paint before the first idle as well as subsequent paints.
                    while time.perf_counter()-start < .65:
                        surface = sample_host(app)
                        now = time.perf_counter()
                        surface["at_ms"] = (now-start)*1000
                        observations.append(surface)
                        maximum_gap = max(maximum_gap, (now-last)*1000)
                        last = now
                        app.update()
                        time.sleep(.005)
                    changes = exposes[index:]
                    records.append({"page": key, "repetition": repetition, "samples": observations,
                                    "first_expose_ms": (changes[0][0]-start)*1000 if changes else None,
                                    "last_expose_ms": (changes[-1][0]-start)*1000 if changes else None,
                                    "expose_count": len(changes), "maximum_ui_gap_ms": maximum_gap})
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
    output = {"navigation": records, "preferences_unchanged": hashes() == before,
              "callback_errors": errors, "blank_candidates": sum(sample["blank_candidate"] for record in records for sample in record["samples"]),
              "scope": "Own HWND host region, 96x64 color samples; no desktop capture; no images saved"}
    target = ROOT/"verification"/"navigation_paint.json"
    target.write_text(json.dumps(output, ensure_ascii=False, indent=2), encoding="utf-8")
    print(json.dumps({key: value for key, value in output.items() if key != "navigation"}, ensure_ascii=False))
    print(json.dumps([{key: value for key, value in row.items() if key != "samples"} for row in records], indent=2))


if __name__ == "__main__":
    run()
