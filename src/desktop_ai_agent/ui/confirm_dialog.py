"""Yes / No popup for a risky click, asked from the agent's worker thread."""
from __future__ import annotations

import threading
import tkinter as tk
from tkinter import ttk
from typing import Callable

from desktop_ai_agent.action.confirm import LATER, NO, YES

TIMEOUT_S = 60.0
_POLL_S = 0.2


def show_confirm(root: tk.Misc, question: str, answer: Callable[[str], None]) -> tk.Toplevel:
    """Build the popup (UI thread only). Escape and closing it mean No; No has the focus,
    so a stray Enter never allows anything."""
    win = tk.Toplevel(root)
    win.title("Allow this click?")
    win.attributes("-topmost", True)
    win.resizable(False, False)

    def choose(value: str) -> None:
        win.destroy()
        answer(value)

    ttk.Label(
        win, text=question, font=("Segoe UI", 11, "bold"), wraplength=380, justify="center"
    ).pack(padx=20, pady=(18, 14))
    buttons = ttk.Frame(win)
    buttons.pack(pady=(0, 16))
    ttk.Button(buttons, text="Yes", command=lambda: choose(YES)).pack(side=tk.LEFT, padx=8)
    no = ttk.Button(buttons, text="No", command=lambda: choose(NO))
    no.pack(side=tk.LEFT, padx=8)

    win.protocol("WM_DELETE_WINDOW", lambda: choose(NO))
    win.bind("<Escape>", lambda _event: choose(NO))
    win.bind("<Return>", lambda _event: choose(NO))
    win.focus_force()
    no.focus_set()
    return win


def ask_on_ui_thread(
    root: tk.Misc,
    question: str,
    stopped: Callable[[], bool],
    timeout: float = TIMEOUT_S,
    show: Callable[..., tk.Toplevel] = show_confirm,
) -> str:
    """Show the popup and block the CALLING (worker) thread until it is answered.

    Returns YES, NO, or LATER when nobody answered within ``timeout`` seconds.
    Pressing Stop closes it and means NO; so does a popup that cannot be shown.
    """
    done = threading.Event()
    box: dict[str, object] = {}

    def finish(value: str) -> None:
        box.setdefault("answer", value)
        done.set()

    def close() -> None:
        win = box.get("win")
        if win is not None:
            try:
                win.destroy()
            except tk.TclError:
                pass  # already gone

    def open_popup() -> None:
        if done.is_set():
            return
        try:
            box["win"] = show(root, question, finish)
        except tk.TclError:
            finish(NO)

    try:
        root.after(0, open_popup)
        waited = 0.0
        while not done.wait(_POLL_S):
            waited += _POLL_S
            if stopped():
                finish(NO)
                root.after(0, close)
            elif waited >= timeout:
                finish(LATER)
                root.after(0, close)
    except (RuntimeError, tk.TclError):  # the app is closing
        return NO
    return str(box.get("answer", NO))
