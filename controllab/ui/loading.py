"""Run the latest calculation away from Tk and show progress for slow work."""

from concurrent.futures import ThreadPoolExecutor
import ctypes
import sys
from time import monotonic
import tkinter as tk

from controllab.ui.design_theme import MONO, PALETTE


def animations_enabled():
    if sys.platform != "win32":
        return True
    enabled = ctypes.c_int()
    spi_getclientareaanimation = 0x1042
    result = ctypes.windll.user32.SystemParametersInfoW(spi_getclientareaanimation, 0, ctypes.byref(enabled), 0)
    return not result or bool(enabled.value)


class LatestCalculation:
    def __init__(self, owner, on_finish):
        self.owner = owner
        self.on_finish = on_finish
        self._executor = ThreadPoolExecutor(max_workers=1)
        self._latest = self._running = self._poll_id = None

    def submit(self, operation, /, *args, context=None, **kwargs):
        self._latest = operation, args, kwargs, context
        if self._running is None:
            self._start()

    def invalidate(self):
        self._latest = None

    def _start(self):
        request = self._latest
        operation, args, kwargs, _ = request
        self._running = request, self._executor.submit(operation, *args, **kwargs)
        self._poll_id = self.owner.after(25, self._poll)

    def _poll(self):
        request, future = self._running
        if not future.done():
            self._poll_id = self.owner.after(25, self._poll)
            return
        self._poll_id = self._running = None
        if request is self._latest:
            self._latest = None
            try:
                result = future.result()
            except Exception as error:
                self.on_finish(request[-1], None, error)
            else:
                self.on_finish(request[-1], result, None)
        elif self._latest is not None:
            self._start()

    def close(self):
        self.invalidate()
        if self._poll_id is not None:
            self.owner.after_cancel(self._poll_id)
            self._poll_id = None
        self._executor.shutdown(wait=False, cancel_futures=True)


class LoadingBand(tk.Canvas):
    """A clipped-segment scan shared by the panel and calculation loaders."""

    segment_count = 12
    frame_ms = 33

    def __init__(self, parent, width=108, height=12):
        super().__init__(parent, width=width, height=height, bg=PALETTE["nav"],
                         borderwidth=0, highlightthickness=0, takefocus=False)
        self._segments = []
        self._phase = None
        self._step = self._frame_id = None
        self._animate = False
        self.bind("<Configure>", self._layout)
        self.bind("<Destroy>", self._destroy_band, add="+")

    def start(self):
        if self._step is None:
            self._step = 0
            self._animate = animations_enabled()
            self._draw_frame()

    def stop(self):
        self._step = None
        if self._frame_id is not None:
            self.after_cancel(self._frame_id)
            self._frame_id = None

    def _layout(self, event):
        self.delete("segment")
        self._segments.clear()
        self._phase = None
        count = self.segment_count
        cell = (event.width - 6) / count
        top, bottom = 2, event.height - 2
        slant = min(4, cell / 3)
        for index in range(count):
            x = 3 + index * cell
            right = x + cell - 1.5
            segment = self.create_polygon(
                x + slant, top, right, top, right - slant, bottom, x, bottom,
                fill=PALETTE["focus"], outline="", tags="segment",
            )
            self._segments.append(segment)
        self._paint()

    def _paint(self):
        count = len(self._segments)
        phase = self._step % (self.segment_count + 4) if self._step is not None and self._animate else 3
        if phase == self._phase:
            return
        previous, self._phase = self._phase, phase
        active = range(phase - 2, phase + 1)
        dirty = set(active) if previous is None else set(active) | set(range(previous - 2, previous + 1))
        for index in dirty:
            if 0 <= index < count:
                color = PALETTE["accent"] if phase - 1 <= index <= phase else (
                    "#a9ad43" if index == phase - 2 else PALETTE["focus"]
                )
                self.itemconfigure(self._segments[index], fill=color)

    def _draw_frame(self):
        self._frame_id = None
        self._paint()
        if self._step is not None and self._animate:
            self._step += 1
            self._frame_id = self.after(self.frame_ms, self._draw_frame)

    def remaining_scan_seconds(self):
        if self._step is None or not self._animate:
            return 0
        return max(0, self.segment_count + 4 - self._step) * self.frame_ms / 1000

    def _destroy_band(self, event):
        if event.widget is self:
            self.stop()


class LoadingProgress(LoadingBand):
    """Reveal a section's loading strip while its calculation is pending."""

    def __init__(self, parent):
        super().__init__(parent)
        self._show_id = None
        self.bind("<Destroy>", self._destroy_progress, add="+")

    def begin(self):
        if self._show_id is None and not self.winfo_manager():
            self._show_id = self.after(170, self._show)

    def _show(self):
        self._show_id = None
        self.pack(side="right", padx=(7, 0))
        self.start()

    def _cancel_show(self):
        if self._show_id is not None:
            self.after_cancel(self._show_id)
            self._show_id = None

    def finish(self):
        self._cancel_show()
        self.stop()
        if self.winfo_exists() and self.winfo_manager():
            self.pack_forget()

    def _destroy_progress(self, event):
        if event.widget is self:
            self._cancel_show()
