"""Native notebook tabs with cached real panes to avoid remapping on selection."""
from __future__ import annotations

import tkinter as tk
from tkinter import ttk

from controllab.ui.navigation_focus import register_cached_notebook


_NativeNotebook = ttk.Notebook


class CachedNotebook(_NativeNotebook):
    """Keep pane contents mapped while native tabs manage empty placeholders.

    Public tab identifiers remain the actual pane widget paths. All panes receive
    the first valid viewport once; subsequent resizes affect only the active pane.
    """

    def __init__(self, master=None, **kwargs):
        super().__init__(master, **kwargs)
        self._real = {}
        self._placeholder = {}
        self._reverse = {}
        self._pane_bindings = {}
        self._pane_rects = {}
        self._layout_id = None
        self._rect = None
        self._requested = None
        self._prewarmed = False
        self._raised = ""
        self._raise_pending = False
        self._dead = False
        self.bind("<<NotebookTabChanged>>", self._changed, add="+")
        self.bind("<Configure>", self._schedule, add="+")
        self.bind("<Map>", self._schedule, add="+")
        self.bind("<Destroy>", self._destroyed, add="+")
        register_cached_notebook(self)

    def _mapped_id(self, tab_id):
        return self._placeholder.get(str(tab_id), tab_id)

    def _resolve(self, tab_id):
        mapped = self._mapped_id(tab_id)
        native = _NativeNotebook.tabs(self)
        index = _NativeNotebook.index(self, mapped)
        if not 0 <= index < len(native):
            raise tk.TclError(f"Invalid tab identifier: {tab_id}")
        return native[index]

    def _create_pane(self, child):
        real = child if isinstance(child, tk.Misc) else self.nametowidget(str(child))
        key = str(real)
        if key in self._placeholder:
            return key, self._placeholder[key], False
        placeholder = ttk.Frame(self, takefocus=False)
        self._real[key] = real
        self._placeholder[key] = str(placeholder)
        self._reverse[str(placeholder)] = key
        placeholder.bind("<Configure>", self._schedule, add="+")
        placeholder.bind("<Map>", self._placeholder_mapped, add="+")
        configure_id = real.bind("<Configure>", self._schedule, add="+")
        destroy_id = real.bind("<Destroy>", lambda event, pane=key: self._pane_destroyed(event, pane), add="+")
        self._pane_bindings[key] = (configure_id, destroy_id)
        return key, str(placeholder), True

    def _place(self, key, rect):
        real = self._real[key]
        if self._pane_rects.get(key) != rect or real.winfo_manager() != "place":
            real.place(in_=self, x=rect[0], y=rect[1], width=rect[2], height=rect[3])
            self._pane_rects[key] = rect

    def _added(self, key):
        # A pane added after warmup must not cover the current one when mapped.
        if self._rect is not None and self._prewarmed:
            self._place(key, self._rect)
            self._raise_pending = True
        self._requested = None
        self._layout()
        self._schedule()

    def add(self, child, **kwargs):
        key, placeholder, created = self._create_pane(child)
        try:
            result = _NativeNotebook.add(self, placeholder, **kwargs)
        except tk.TclError:
            if created:
                self._drop_pane(key)
            raise
        self._added(key)
        return result

    def insert(self, pos, child, **kwargs):
        native_pos = self._mapped_id(pos)
        key, placeholder, created = self._create_pane(child)
        try:
            result = _NativeNotebook.insert(self, native_pos, placeholder, **kwargs)
        except tk.TclError:
            if created:
                self._drop_pane(key)
            raise
        self._added(key)
        return result

    def select(self, tab_id=None):
        if tab_id is None:
            selected = _NativeNotebook.select(self)
            return self._reverse.get(selected, selected)
        previous = self.select()
        focus = str(self.tk.call("focus"))
        result = _NativeNotebook.select(self, self._mapped_id(tab_id))
        self._layout()
        self._schedule()
        if self.select() != previous and previous and (focus == previous or focus.startswith(previous + ".")):
            # A cached pane stays mapped: do not leave typing directed into a
            # covered entry. Unrelated external focus remains untouched.
            self.focus_set()
        return result

    def tabs(self):
        return tuple(self._reverse.get(tab, tab) for tab in _NativeNotebook.tabs(self))

    def tab(self, tab_id, option=None, **kwargs):
        # Mutating "current" may change selection before the call returns.
        native = self._resolve(tab_id) if kwargs else self._mapped_id(tab_id)
        result = _NativeNotebook.tab(self, native, option, **kwargs)
        if kwargs:
            placeholder = native
            key = self._reverse[placeholder]
            if str(_NativeNotebook.tab(self, placeholder, "state")) == "hidden":
                self._real[key].place_forget()
            elif self._rect is not None:
                self._place(key, self._pane_rects.get(key, self._rect))
                self._raise_pending = True
            self._layout()
            self._schedule()
        return result

    def index(self, tab_id):
        return _NativeNotebook.index(self, self._mapped_id(tab_id))

    def hide(self, tab_id):
        placeholder = self._resolve(tab_id)
        key = self._reverse[placeholder]
        result = _NativeNotebook.hide(self, placeholder)
        self._real[key].place_forget()
        self._layout()
        self._schedule()
        return result

    def forget(self, tab_id):
        placeholder = self._resolve(tab_id)
        key = self._reverse[placeholder]
        result = _NativeNotebook.forget(self, placeholder)
        self._drop_pane(key)
        self._layout()
        self._schedule()
        return result

    def _drop_pane(self, key, destroying=False):
        real = self._real.pop(key, None)
        placeholder = self._placeholder.pop(key, None)
        if placeholder is None:
            return
        self._reverse.pop(placeholder, None)
        bindings = self._pane_bindings.pop(key, ())
        self._pane_rects.pop(key, None)
        if real is not None and not destroying:
            real.place_forget()
            for sequence, callback in zip(("<Configure>", "<Destroy>"), bindings):
                if callback:
                    real.unbind(sequence, callback)
        self.nametowidget(placeholder).destroy()
        self._requested = None
        if self._raised == key:
            self._raised = ""

    def _pane_destroyed(self, event, key):
        if self._dead or event.widget is not self._real.get(key):
            return
        placeholder = self._placeholder[key]
        _NativeNotebook.forget(self, placeholder)
        self._drop_pane(key, destroying=True)
        self._layout()
        self._schedule()

    def _placeholder_mapped(self, event):
        if not self._dead and str(event.widget) == _NativeNotebook.select(self):
            self._raise_pending = True
            self._schedule()

    def _changed(self, event=None):
        self._layout()
        self._schedule()

    def _schedule(self, event=None):
        if not self._dead and self._layout_id is None:
            self._layout_id = self.after_idle(self._deferred_layout)

    def _deferred_layout(self):
        self._layout_id = None
        self._layout()

    def _layout(self):
        if self._dead or not self._real:
            return
        requested = (max(real.winfo_reqwidth() for real in self._real.values()),
                     max(real.winfo_reqheight() for real in self._real.values()))
        if requested != self._requested:
            self._requested = requested
            for placeholder in self._placeholder.values():
                self.nametowidget(placeholder).configure(width=requested[0], height=requested[1])
        selected = _NativeNotebook.select(self)
        key = self._reverse.get(selected)
        if key is None:
            self._raised = ""
            return
        placeholder = self.nametowidget(selected)
        width, height = placeholder.winfo_width(), placeholder.winfo_height()
        if width > 1 and height > 1:
            self._rect = (placeholder.winfo_x(), placeholder.winfo_y(), width, height)
        # A just-selected native placeholder can report 1x1 until its layout pass.
        # Keep the previous viewport, including the selected pane's cached size.
        rect = self._rect
        if rect is None:
            return
        if not self._prewarmed:
            for pane, native in self._placeholder.items():
                if str(_NativeNotebook.tab(self, native, "state")) != "hidden":
                    self._place(pane, rect)
            self._prewarmed = True
            self._raise_pending = True
        else:
            self._place(key, rect)
        if self._raised != key or self._raise_pending:
            self._real[key].tkraise()
            self._raised = key
            self._raise_pending = False

    def _cancel_layout(self):
        if self._layout_id is not None:
            self.after_cancel(self._layout_id)
            self._layout_id = None

    def _destroyed(self, event):
        if event.widget is self:
            self._dead = True
            self._cancel_layout()

    def destroy(self):
        self._dead = True
        self._cancel_layout()
        super().destroy()
        self._real.clear()
        self._placeholder.clear()
        self._reverse.clear()
