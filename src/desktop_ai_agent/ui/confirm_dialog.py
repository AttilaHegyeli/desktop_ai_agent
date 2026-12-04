"""Yes / No popup for a risky click, asked from the agent's worker thread.

Styled like the chat bar (its card, colours and pill buttons), slightly see-through,
in the middle of the primary monitor.
"""
from __future__ import annotations

import threading
import tkinter as tk
from typing import Callable

from desktop_ai_agent.action.confirm import LATER, NO, YES
from desktop_ai_agent.ui import overlay_bar as style

TIMEOUT_S = 60.0
_POLL_S = 0.2

_ALPHA = 0.94  # see-through, but the question stays easy to read
_WIDTH = 440
_PAD = 10  # room around the card for its shadow
_RADIUS = 26
_BUTTON_W = 120
_BUTTON_H = 38


def centred(width: int, height: int, screen_width: int, screen_height: int) -> tuple[int, int]:
    """Top-left corner that puts a window in the middle of the screen."""
    return max(0, (screen_width - width) // 2), max(0, (screen_height - height) // 2)


def show_confirm(root: tk.Misc, question: str, answer: Callable[[str], None]) -> tk.Toplevel:
    """Build the popup (UI thread only). Escape and Enter mean No, so a stray key never
    allows anything. It has no title bar and can be dragged by the card."""
    win = tk.Toplevel(root)
    win.withdraw()  # shown once it has its size and place
    win.title("Allow this click?")
    win.overrideredirect(True)
    win.attributes("-topmost", True)
    try:
        win.attributes("-transparentcolor", style._KEY)  # rounded corners
        win.attributes("-alpha", _ALPHA)
    except tk.TclError:
        pass
    win.configure(bg=style._KEY)

    def choose(value: str) -> None:
        win.destroy()
        answer(value)

    canvas = tk.Canvas(win, width=_WIDTH, bg=style._KEY, highlightthickness=0, bd=0)
    canvas.pack()
    middle = _WIDTH / 2

    canvas.create_oval(34, 31, 44, 41, fill=style._ACCENT, outline="")
    canvas.create_text(
        54, 36, text="Allow this click?", anchor="w", fill=style._MUTED,
        font=("Segoe UI Semibold", 10),
    )
    text = canvas.create_text(
        middle, 62, text=question, anchor="n", width=_WIDTH - 72, justify="center",
        fill=style._FG, font=("Segoe UI Semibold", 12),
    )
    buttons_y = canvas.bbox(text)[3] + 22  # a long question pushes them down
    height = int(buttons_y + _BUTTON_H + 28)
    canvas.configure(height=height)

    # Soft shadow, then the card, drawn behind the text.
    layers = [("#e9eaf0", 1, 2, ""), (style._SHADOW, 1, 3, ""), ("#d8dae4", 1, 4, ""),
              (style._CARD, 0, 0, style._CARD_STROKE)]
    for fill, dx, dy, outline in layers:
        shape = style._round_rect(
            canvas, _PAD + dx, _PAD + dy, _WIDTH - _PAD + dx, height - _PAD + dy, _RADIUS,
            fill=fill, outline=outline, tags="card",
        )
    canvas.tag_lower("card")

    def button(label: str, value: str, x: float, **colours: str) -> None:
        widget = style.RoundButton(
            canvas, text=label, command=lambda: choose(value), pill_width=_BUTTON_W,
            diameter=_BUTTON_H, font=("Segoe UI Semibold", 10), widget_bg=style._CARD, **colours,
        )
        canvas.create_window(x, buttons_y, window=widget, anchor="n")

    # No carries the accent outline: it is what the keyboard picks.
    button("No", NO, middle - _BUTTON_W / 2 - 7, fill=style._CHIP, fg=style._FG,
           stroke=style._ACCENT, active_fill=style._ACCENT_SOFT)
    button("Yes", YES, middle + _BUTTON_W / 2 + 7, fill=style._SEND, fg=style._WHITE,
           active_fill=style._SEND_HI)

    grab = [0, 0]

    def start_drag(event: tk.Event) -> None:
        grab[:] = [event.x_root - win.winfo_x(), event.y_root - win.winfo_y()]

    def drag(event: tk.Event) -> None:
        win.geometry(f"+{event.x_root - grab[0]}+{event.y_root - grab[1]}")

    canvas.bind("<ButtonPress-1>", start_drag)
    canvas.bind("<B1-Motion>", drag)
    win.bind("<Escape>", lambda _event: choose(NO))
    win.bind("<Return>", lambda _event: choose(NO))

    x, y = centred(_WIDTH, height, win.winfo_screenwidth(), win.winfo_screenheight())
    win.geometry(f"{_WIDTH}x{height}+{x}+{y}")
    win.deiconify()
    win.lift()
    win.focus_force()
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
