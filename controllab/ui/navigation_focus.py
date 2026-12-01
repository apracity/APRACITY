"""Keep keyboard traversal inside the selected, mapped navigation panes.

Cached panes remain mapped to avoid native repaint gaps. Tk's normal traversal
does not distinguish a covered pane from its selected sibling, so filter only
that extra condition and retain Tk's own takefocus/disabled traversal rules.
No interpreter-wide Tcl procedures or individual widget options are changed.
"""
from __future__ import annotations

import time
import tkinter as tk
import weakref


_registries = weakref.WeakKeyDictionary()


class _FocusRegistry:
    def __init__(self, root):
        self._root = weakref.ref(root)
        self._notebooks = weakref.WeakSet()
        self._overlays = weakref.WeakKeyDictionary()
        self._bindings = weakref.WeakKeyDictionary()
        self._activations = weakref.WeakKeyDictionary()
        self._pending_activations = weakref.WeakKeyDictionary()
        self._root_bindings = []
        for sequence, callback in (
            ("<Tab>", self._forward),
            ("<Shift-Tab>", self._backward),
            ("<ISO_Left_Tab>", self._backward),
            ("<Destroy>", self._root_destroyed),
        ):
            try:
                identifier = root.bind(sequence, callback, add="+")
            except tk.TclError:
                if "ISO_Left_Tab" not in sequence:
                    raise
                continue  # This keysym is absent in some Windows Tk builds.
            self._root_bindings.append((sequence, identifier))

    def register(self, notebook):
        if notebook in self._notebooks:
            return
        self._notebooks.add(notebook)
        reference = weakref.ref(notebook)

        def activated(event):
            current = reference()
            if current is not None:
                self._native_activation(current, event)

        def destroyed(event):
            current = reference()
            if current is not None and event.widget is current:
                self._unregister(current)

        # These bindings only observe the native class action that follows.
        # In particular, the native Left/Right/Ctrl-Tab handlers still return
        # break; no descendant-wide Ctrl-Tab behavior is added here.
        bindings = []
        for sequence in ("<Button-1>", "<Left>", "<Right>", "<Control-Tab>",
                         "<Control-Shift-Tab>", "<Control-ISO_Left_Tab>"):
            try:
                identifier = notebook.bind(sequence, activated, add="+")
            except tk.TclError:
                if "ISO_Left_Tab" not in sequence:
                    raise
                continue
            bindings.append((sequence, identifier))
        bindings.append(("<Destroy>", notebook.bind("<Destroy>", destroyed, add="+")))
        self._bindings[notebook] = bindings

    def _ancestors(self, path):
        root = self._root()
        ancestors = set()
        while path and path not in ancestors:
            ancestors.add(path)
            path = str(root.tk.call("winfo", "parent", path))
        return ancestors

    def _active(self, path):
        root = self._root()
        if root is None or not path:
            return False
        try:
            ancestors = self._ancestors(str(path))
            for owner, reference in tuple(self._overlays.items()):
                overlay = reference()
                if (overlay is not None and str(owner) in ancestors and overlay.winfo_exists()
                        and getattr(overlay, "visible", overlay.winfo_manager())
                        and str(overlay) not in ancestors):
                    return False
            for notebook in tuple(self._notebooks):
                if str(notebook) not in ancestors:
                    continue
                selected = notebook.select()
                if any(pane in ancestors and pane != selected for pane in notebook.tabs()):
                    return False
            pages = getattr(root, "pages", {})
            current = pages.get(getattr(root, "current_page", None))
            if current is not None and any(str(page) in ancestors and page is not current
                                           for page in pages.values()):
                return False
            return True
        except tk.TclError:
            return False

    def _traverse(self, event, forward):
        root = self._root()
        if root is None or not self._notebooks:
            return None
        command = "tk_focusNext" if forward else "tk_focusPrev"
        start = str(event.widget)
        visited, skipped = {start}, False
        try:
            target = str(root.tk.call(command, start))
            while target and target not in visited:
                visited.add(target)
                if self._active(target):
                    if not skipped:
                        # Leave the ordinary All binding and existing root
                        # bindings alone when Tk's first choice is valid.
                        return None
                    root.tk.call("tk::TabToWindow", target)
                    return "break"
                skipped = True
                target = str(root.tk.call(command, target))
            # Do not let All fall through to a rejected pane after a full cycle.
            return "break" if skipped or not self._active(start) else None
        except tk.TclError:
            return "break"

    def _forward(self, event):
        return self._traverse(event, True)

    def _backward(self, event):
        return self._traverse(event, False)

    def _native_activation(self, notebook, event):
        root = self._root()
        try:
            self._cancel_activation(notebook)
            previous_focus = str(root.tk.call("focus"))
            if previous_focus == str(notebook):
                return
            self._activations[notebook] = (notebook.select(), previous_focus, time.monotonic())
            reference = weakref.ref(notebook)

            def complete():
                current = reference()
                if current is not None:
                    self._pending_activations.pop(current, None)
                    self._finish_native_activation(current)

            # Native ActivateTab calls update idletasks before setting focus.
            # A timer runs after the class binding, unlike after_idle. Moving
            # from a child to an ancestor also need not emit ancestor FocusIn.
            self._pending_activations[notebook] = root.after(0, complete)
        except tk.TclError:
            self._activations.pop(notebook, None)

    def _finish_native_activation(self, notebook):
        if notebook not in self._notebooks:
            return
        activation = self._activations.pop(notebook, None)
        if activation is None:
            return
        old_tab, old_focus, activated = activation
        root = self._root()
        try:
            selected = notebook.select()
            if (time.monotonic()-activated > 2 or selected == old_tab
                    or str(root.tk.call("focus")) != str(notebook)
                    or not self._active(str(notebook))):
                return
            # Native Tcl ActivateTab sees an empty placeholder. Restore its
            # normal first-control behavior using the corresponding real pane.
            target = str(root.tk.call("ttk::focusFirst", selected))
            visited = set()
            while target and target not in visited:
                visited.add(target)
                if target != selected and not target.startswith(selected + "."):
                    return
                if self._active(target):
                    root.tk.call("tk::TabToWindow", target)
                    return
                target = str(root.tk.call("tk_focusNext", target))
        except tk.TclError:
            pass

    def _cancel_activation(self, notebook):
        self._activations.pop(notebook, None)
        pending = self._pending_activations.pop(notebook, None)
        if pending is not None:
            try:
                self._root().after_cancel(pending)
            except tk.TclError:
                pass

    def _unregister(self, notebook):
        self._notebooks.discard(notebook)
        self._cancel_activation(notebook)
        self._bindings.pop(notebook, None)
        # Leave root bindings until the root is destroyed. Tk may already have
        # copied its Destroy binding script for this child event. Deleting that
        # Tcl command here causes an invalid-command error later in dispatch.
        # Empty registries delegate Tab to Tk, and future notebooks reuse them.

    def _root_destroyed(self, event):
        if event.widget is self._root():
            for notebook in tuple(self._pending_activations):
                self._cancel_activation(notebook)
            self._notebooks.clear()
            self._overlays.clear()
            self._bindings.clear()
            self._activations.clear()
            self._root_bindings.clear()
            _registries.pop(self._root(), None)
            # Tkinter Misc.destroy deletes Tcl callback commands only after
            # the current whole-root Destroy dispatch has finished.


def register_cached_notebook(notebook):
    """Register once on the Tk thread; unregister automatically on destruction.

    The notebook's tabs()/select() must expose real pane paths. Existing widget
    bindings are retained, and native class key handling remains in charge.
    """
    root = notebook.winfo_toplevel()
    registry = _registries.get(root)
    if registry is None:
        registry = _FocusRegistry(root)
        _registries[root] = registry
    registry.register(notebook)


def register_embedded_overlay(owner, overlay):
    """Skip covered controls while retaining their cached layout and state."""
    root = owner.winfo_toplevel()
    registry = _registries.get(root)
    if registry is None:
        registry = _FocusRegistry(root)
        _registries[root] = registry
    registry._overlays[owner] = weakref.ref(overlay)
