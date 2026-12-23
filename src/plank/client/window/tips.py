"""A short explanation that appears when the mouse rests on a button."""

import tkinter as tk
from collections.abc import Callable

DELAY = 400  # milliseconds


class Tip:
    """`words` is asked each time, because the reason why a button is grey changes."""

    def __init__(self, widget: tk.Widget, words: Callable[[], str]):
        self._widget, self._words = widget, words
        self._waiting: str | None = None
        self._shown: tk.Toplevel | None = None
        widget.bind("<Enter>", self._wait, add="+")
        for event in ("<Leave>", "<ButtonPress>", "<Destroy>"):
            widget.bind(event, self._hide, add="+")

    def _wait(self, _event) -> None:
        self._hide()
        self._waiting = self._widget.after(DELAY, self._show)

    def _show(self) -> None:
        self._waiting = None
        self._shown = tip = tk.Toplevel(self._widget)
        tip.wm_overrideredirect(True)  # no title bar
        words = tk.Label(tip, text=self._words(), justify="left", wraplength=340, padx=8, pady=5)
        words.configure(background="#ffffe8", foreground="#202020", relief="solid", borderwidth=1)
        words.pack()
        tip.update_idletasks()
        left = min(self._widget.winfo_rootx(), tip.winfo_screenwidth() - tip.winfo_reqwidth() - 8)
        top = self._widget.winfo_rooty() + self._widget.winfo_height() + 4
        if top + tip.winfo_reqheight() > tip.winfo_screenheight() - 50:  # leave room for the taskbar
            top = self._widget.winfo_rooty() - tip.winfo_reqheight() - 4
        tip.geometry(f"+{left}+{top}")

    def _hide(self, _event=None) -> None:
        if self._waiting:
            self._widget.after_cancel(self._waiting)
            self._waiting = None
        if self._shown:
            self._shown.destroy()
            self._shown = None
