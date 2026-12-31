"""Only allocate the visible workspace. Navigation never covers the window."""
from tkinter import ttk


class WorkspaceViewport(ttk.Frame):
    def __init__(self, parent, keys):
        super().__init__(parent)
        self.pages = {key: ttk.Frame(self) for key in keys}
        self._size = self._current = self._pending = self._commit_id = None
        self._allocated = {}
        self._closed = False
        self.bind("<Configure>", self._viewport_configured, add="+")
        self.bind("<Destroy>", self._destroyed, add="+")

    @property
    def busy(self):
        return self._commit_id is not None

    def show(self, key):
        self._cancel_pending()
        previous, self._current = self._current, key
        if previous is not None and previous != key:
            # Retain mapped pages at the current size. Avoid a recursive
            # Win32 unmap/map for every child on each round trip.
            # navigation_focus already filters covered descendants on Tab.
            focused = self.focus_get()
            if focused and str(focused).startswith(str(self.pages[previous]) + "."):
                self.pages[key].focus_set()
        self._place_current()

    def navigate(self, label, action):
        if self._closed:
            return
        if not self.winfo_viewable():
            action()
            return
        self._pending = action
        if not self.busy:
            self._commit_id = self.after_idle(self._commit)

    def _commit(self):
        action, self._pending = self._pending, None
        self._commit_id = None
        if action and not self._closed:
            action()

    def _viewport_configured(self, event):
        size = event.width, event.height
        if self._closed or min(size) <= 1 or size == self._size:
            return
        for name, page in self.pages.items():
            if name != self._current and page.winfo_manager():
                page.place_forget()
        self._size = size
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

    def _cancel_pending(self):
        if self.busy:
            self.after_cancel(self._commit_id)
        self._pending = self._commit_id = None

    def shutdown(self):
        self._closed = True
        self._cancel_pending()

    def _destroyed(self, event):
        if event.widget is self:
            self.shutdown()
