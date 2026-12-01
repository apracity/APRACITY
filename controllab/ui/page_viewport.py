"""Reveal completed workspace layouts behind a window-wide loading cover."""

import math
from tkinter import ttk

from controllab.ui.loading import LoadingOverlay, paint_window
from controllab.ui.navigation_focus import register_embedded_overlay


class WorkspaceViewport(ttk.Frame):
    def __init__(self, parent, keys):
        super().__init__(parent)
        self.window = self.winfo_toplevel()
        self.pages = {key: ttk.Frame(self) for key in keys}
        self._size = self._current = self._window_size = None
        self._allocated = {}
        self._pending = self._commit_id = self._reveal_id = None
        self._resizing = self._closed = False
        self._window_mode = self._mode()
        self.loading = LoadingOverlay(self.window)
        register_embedded_overlay(self.window, self.loading)
        self.bind("<Configure>", self._viewport_configured, add="+")
        self.bind("<Destroy>", self._destroyed, add="+")
        self._window_binding = self.window.bind("<Configure>", self._window_configured, add="+")

    @property
    def busy(self):
        return self.loading.visible

    def show(self, key):
        self._pending = None
        previous, self._current = self._current, key
        if previous is not None and previous != key:
            self.pages[previous].place_forget()
        self._place_current()

    def navigate(self, label, action):
        if not self.winfo_viewable():
            action()
            return
        self._pending = action
        self.loading.show(f"正在打开 {label}")
        self._schedule_commit()

    def _mode(self):
        return self.window.state() == "zoomed", self.tk.getboolean(self.window.attributes("-fullscreen"))

    def _window_configured(self, event):
        if self._closed or event.widget is not self.window:
            return
        mode = self._mode()
        size = event.width, event.height
        changed = size != self._window_size or mode != self._window_mode
        initialized = self._window_size is not None and self._size is not None
        self._window_mode, self._window_size = mode, size
        if not initialized or not self.winfo_viewable() or min(size) <= 1:
            return
        if changed:
            self._resizing = True
            self.loading.show("正在调整窗口")
            self._schedule_commit()
        elif self.busy:
            self.loading.align()

    def _viewport_configured(self, event):
        size = event.width, event.height
        if self._closed or min(size) <= 1 or size == self._size:
            return
        self._size = size
        if self.busy:
            self._schedule_commit()
        else:
            self._place_current()

    def _place_current(self):
        if self._current is None:
            return
        page = self.pages[self._current]
        if self._size is not None and (
            page.winfo_manager() != "place" or self._allocated.get(self._current) != self._size
        ):
            width, height = self._size
            page.place(x=0, y=0, width=width, height=height)
            self._allocated[self._current] = self._size
        page.tkraise()

    def _schedule_commit(self):
        self._cancel("_commit_id")
        self._cancel("_reveal_id")
        self._commit_id = self.after(115 if self._resizing else 26, self._commit)

    def _commit(self):
        self._commit_id = None
        action, self._pending = self._pending, None
        previous = self._current
        try:
            if action is not None:
                action()
            if self._current == previous:
                self._place_current()
        finally:
            self._reveal_id = self.after_idle(self._after_layout)

    def _after_layout(self):
        self._reveal_id = None
        paint_window(self.window)
        if not self._closed and self._commit_id is None:
            remaining = math.ceil(self.loading.remaining_seconds() * 1000)
            self._reveal_id = self.after(max(16, remaining), self._reveal)

    def _reveal(self):
        self._reveal_id = None
        self.window.update_idletasks()
        if self._closed or self._commit_id is not None:
            return
        remaining = math.ceil(self.loading.remaining_seconds() * 1000)
        if remaining > 0 and self.window.winfo_viewable():
            self._reveal_id = self.after(remaining, self._reveal)
            return
        self._resizing = False
        self.loading.hide()

    def _cancel(self, name):
        job = getattr(self, name)
        if job is not None:
            self.after_cancel(job)
            setattr(self, name, None)

    def shutdown(self):
        if self._closed:
            return
        self._closed = True
        self._pending = None
        self._cancel("_commit_id")
        self._cancel("_reveal_id")
        if self.loading.winfo_exists():
            self.loading.destroy()
        self.window.unbind("<Configure>", self._window_binding)

    def _destroyed(self, event):
        if event.widget is self:
            self.shutdown()
