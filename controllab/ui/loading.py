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


class LoadingOverlay(tk.Toplevel):
    """An owned surface that covers the client area while it is repainted."""

    minimum_seconds = .72

    def __init__(self, owner):
        super().__init__(owner, bg=PALETTE["nav"], takefocus=False)
        self.withdraw()
        self.overrideredirect(True)
        self.transient(owner)
        self.owner = owner
        self._visible = False
        self._shown_at = self._rectangle = None
        self.bind("<Map>", self._mapped, add="+")

        self.rail = tk.Canvas(self, bg=PALETTE["nav"], highlightthickness=0, takefocus=False)
        self.rail.place(x=0, y=0, relwidth=1, relheight=1)
        self.rail.bind("<Configure>", self._draw_rail)

        panel = tk.Frame(self, bg=PALETTE["nav"], padx=16)
        panel.place(relx=.5, rely=.5, anchor="center")
        badge = tk.Canvas(panel, width=55, height=49, bg=PALETTE["nav"], highlightthickness=0)
        badge.pack(side="left", padx=(0, 14))
        badge.create_polygon(0, 0, 54, 0, 54, 34, 40, 48, 0, 48, fill=PALETTE["accent"], outline="")
        badge.create_text(26, 22, text="C/L", font=(MONO, 15, "bold"), fill=PALETTE["ink"])

        details = tk.Frame(panel, bg=PALETTE["nav"])
        details.pack(side="left")
        self.message = tk.Label(details, bg=PALETTE["nav"], fg=PALETTE["card"],
                                font=("Microsoft YaHei UI", 13, "bold"), anchor="w")
        self.message.pack(fill="x", pady=(0, 4))
        self.band = LoadingBand(details, width=296, height=13)
        self.band.pack(fill="x")

    @property
    def visible(self):
        return self._visible

    def align(self):
        owner = self.owner
        rectangle = owner.winfo_width(), owner.winfo_height(), owner.winfo_rootx(), owner.winfo_rooty()
        if rectangle != self._rectangle:
            self._rectangle = rectangle
            width, height, x, y = rectangle
            self.geometry(f"{width}x{height}+{x}+{y}")

    def show(self, message):
        self.message.configure(text=message)
        self.align()
        if not self.visible:
            self._visible = True
            self.deiconify()
            self.lift()

    def _mapped(self, event):
        if event.widget is self and self._visible and self._shown_at is None:
            if sys.platform == "win32":
                self._own_native_window()
            self._shown_at = monotonic()
            self.band.start()

    def _own_native_window(self):
        user32 = ctypes.windll.user32
        ancestor = user32.GetAncestor
        ancestor.argtypes = (ctypes.c_void_p, ctypes.c_uint)
        ancestor.restype = ctypes.c_void_p
        cover, owner = (ancestor(widget.winfo_id(), 2) for widget in (self, self.owner))
        get_long = getattr(user32, "GetWindowLongPtrW", user32.GetWindowLongW)
        set_long = getattr(user32, "SetWindowLongPtrW", user32.SetWindowLongW)
        get_long.argtypes = (ctypes.c_void_p, ctypes.c_int)
        get_long.restype = ctypes.c_ssize_t
        set_long.argtypes = (ctypes.c_void_p, ctypes.c_int, ctypes.c_ssize_t)
        set_long.restype = ctypes.c_ssize_t
        owner_index, extended_style_index = -8, -20
        no_activate, tool_window = 0x08000000, 0x00000080
        set_long(cover, owner_index, owner)
        set_long(cover, extended_style_index, get_long(cover, extended_style_index) | no_activate | tool_window)

    def remaining_seconds(self):
        if self._shown_at is None:
            return self.minimum_seconds if self._visible else 0
        remaining = self.minimum_seconds - (monotonic() - self._shown_at)
        return max(remaining, self.band.remaining_scan_seconds())

    def hide(self):
        self.band.stop()
        self._shown_at = None
        self._visible = False
        self.withdraw()

    def _draw_rail(self, event):
        self.rail.delete("rail")
        w, h = event.width, event.height
        if w < 50 or h < 50:
            return
        self.rail.create_line(0, h - 2, w, h - 2, fill=PALETTE["focus"], tags="rail")
        self.rail.create_line(0, h - 2, 132, h - 2, fill=PALETTE["accent"], width=2, tags="rail")
        for x, dx in ((24, 1), (w - 24, -1)):
            for y, dy in ((24, 1), (h - 24, -1)):
                self.rail.create_line(x, y + dy * 28, x, y, x + dx * 28, y,
                                      fill=PALETTE["focus"], tags="rail")


def paint_window(window):
    """Flush Tk and the owned Win32 client before removing its cover."""
    window.update_idletasks()
    if sys.platform == "win32" and window.winfo_viewable():
        redraw = ctypes.windll.user32.RedrawWindow
        redraw.argtypes = (ctypes.c_void_p, ctypes.c_void_p, ctypes.c_void_p, ctypes.c_uint)
        redraw.restype = ctypes.c_int
        invalidate, all_children, update_now = 0x0001, 0x0080, 0x0100
        redraw(window.winfo_id(), None, None, invalidate | all_children | update_now)
        ctypes.windll.dwmapi.DwmFlush()
