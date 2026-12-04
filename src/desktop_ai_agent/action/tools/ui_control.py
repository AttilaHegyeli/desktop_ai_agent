"""Point at and click on-screen elements found through UI Automation (LLM path).

Flow the model follows:
  1. list_elements(area)   -> numbered list of visible clickable elements (remembered here)
  2. move_mouse(element)   -> rescan, then put the pointer on its centre (and click)

Web pages use the same tools. When the agent's own browser is in front (or area is
"page") the list comes from the page itself through ``page_control``, and click /
type_text / move_mouse act inside the page by that number (no real mouse). When the
user's OWN browser is in front, its page is handed over to the agent's browser first.
Only one list is valid at a time, desktop or page, so a number always means one thing.

The model only ever passes an area name, an element number and a mouse button.
Absolute-coordinate helpers live in ``pointer_control`` (hand / sensors).

Safety (shared with pointer_control via mouse_safety):
  - after a click the element list is cleared
  - click rate limits and emergency corner stop
  - a risky element is clicked only after the user says yes (``action/confirm.py``);
    type_text presses Enter only in web search fields
"""
from __future__ import annotations

import re
from dataclasses import dataclass, field
from typing import Any

from desktop_ai_agent.action.confirm import NeedsConfirmation
from desktop_ai_agent.action.tools import mouse_safety, mouse_win32, page_control
from desktop_ai_agent.input.element_ranking import rank_by_request
from desktop_ai_agent.input.page_elements import TEXT_TYPES as PAGE_TEXT_TYPES
from desktop_ai_agent.input.page_elements import PageElement
from desktop_ai_agent.input.ui_elements import (
    UiElement,
    format_for_model,
    match_element,
)

AREAS = ("active", "taskbar", "desktop", "all", "page")
BUTTONS = mouse_safety.BUTTONS
MAX_AGE_SECONDS = 60.0
MAX_LISTED = 60
MIN_CLICK_GAP = mouse_safety.MIN_CLICK_GAP
MAX_CLICKS_PER_MINUTE = mouse_safety.MAX_CLICKS_PER_MINUTE
CORNER_PX = mouse_safety.CORNER_PX
CORNER_LOCK_SECONDS = mouse_safety.CORNER_LOCK_SECONDS
TEXT_TYPES = ("Edit", "ComboBox", "Document")
MAX_TEXT = mouse_safety.MAX_TEXT

_DESKTOP_CLASSES = ("Progman", "WorkerW")
_RISKY = re.compile(
    r"\b(delete|remove|uninstall|send|pay|buy|purchase|format|erase|"
    r"sign\s*out|log\s*out|shut\s*down|restart|"
    r"turn\s*in|hand\s*in|unsubmit|submit|post|publish|merge|comment)\b",  # web: school work, posts
    re.IGNORECASE,
)


@dataclass
class _LastList:
    elements: dict[int, UiElement | PageElement] = field(default_factory=dict)
    taken_at: float = 0.0


_last: _LastList | None = None
_cleared_by: str | None = None

# Aliases so existing tests can patch ``ui_control._set_cursor`` etc.
_now = mouse_safety.now
_monitors = mouse_safety.monitors
_cursor_pos = mouse_win32.cursor_pos
_set_cursor = mouse_win32.set_cursor
_click = mouse_win32.click
_paste = mouse_win32.paste
in_corner = mouse_safety.in_corner


def reset() -> None:
    """Forget the remembered list, click history and emergency lock."""
    global _last, _cleared_by
    _last = None
    _cleared_by = None
    mouse_safety.reset()


def clear_list_after_action(reason: str) -> None:
    """Used by pointer_control after absolute click/type/drag-down."""
    global _last, _cleared_by
    _last, _cleared_by = None, reason


def filter_area(
    elements: list[UiElement], area: str, foreground: tuple[int, str] | None
) -> list[UiElement]:
    """Keep the elements of one area. ``foreground`` = (hwnd, class) in front."""
    if area == "all":
        return list(elements)
    if area in ("taskbar", "desktop"):
        return [e for e in elements if e.app == area]
    if foreground is None:
        return []
    hwnd, cls = foreground
    if cls in _DESKTOP_CLASSES:
        return [e for e in elements if e.app == "desktop"]
    return [e for e in elements if e.hwnd == hwnd]


def by_window_order(elements: list[UiElement], z_order: list[int]) -> list[UiElement]:
    """Front window's elements first; screen order kept inside a window.

    `z_order` is window handles, front first. Elements of a window not in it (unknown
    handle) go last, so a failed lookup never hides anything, it only stops sorting.
    """
    rank = {hwnd: i for i, hwnd in enumerate(z_order)}
    return sorted(elements, key=lambda e: rank.get(e.hwnd, len(rank)))


_PLACEHOLDER = re.compile(r"(\.\.\.|\u2026)\s*$")  # "Add a comment..." ends like a box's placeholder


def risky_word(name: str, web: bool = False) -> str | None:
    """The risky word in an element's name, or None.

    On a web page (`web`), "comment" in a placeholder name ("Add a comment...") is not
    risky: that only opens the box (owner, 2026-11-25: the agent may type a comment, the
    user sends it). The send button itself is caught by page_control's page-code check,
    which asks the user before clicking.
    """
    for match in _RISKY.finditer(name or ""):
        if web and match.group(0).casefold() == "comment" and _PLACEHOLDER.search(name):
            continue
        return match.group(0)
    return None


def _bounds(monitors: list[Any]) -> tuple[int, int, int, int] | None:
    if not monitors:
        return None
    return (
        min(m.left for m in monitors),
        min(m.top for m in monitors),
        max(m.right for m in monitors),
        max(m.bottom for m in monitors),
    )


def _on_a_monitor(x: int, y: int, monitors: list[Any]) -> bool:
    return any(m.left <= x < m.right and m.top <= y < m.bottom for m in monitors)


def list_elements(area: str = "active", request: str = "", cloud: bool = False) -> dict[str, Any]:
    """Scan once, keep ``area``, remember the list and return it as numbered text.

    Elements matching ``request`` (the user's words) are moved first BEFORE the list is
    cut to ``MAX_LISTED``, so the one the user means is not cut off in a busy window.
    A web page in front (or area "page") is listed from the page; ``cloud`` says the
    model runs in the cloud (private sites then need the user's OK first).
    """
    global _last, _cleared_by
    if area not in AREAS:
        raise ValueError(f"area must be one of {list(AREAS)}, got '{area}'")
    if area in ("active", "page"):
        front = _foreground()
        hwnd = front[0] if front else None
        kind = _browser_kind(hwnd)
        if area == "page" or kind == "agent":
            return _remember_page(*_list_page(request, cloud, hwnd if kind == "user" else None, False))
        if kind == "user":
            try:
                return _remember_page(*_list_page(request, cloud, hwnd, True))
            except page_control.HandOverFailed:
                pass  # not a web page (e.g. a new-tab page): list the window as usual
    monitors = _monitors()
    elements = _scan(_bounds(monitors))
    picked = filter_area(elements, area, _foreground() if area == "active" else None)
    named = [e for e in picked if e.name]  # the model matches by name, so unnamed ones are useless
    if area == "all":
        named = by_window_order(named, _z_order())
    # Stable sort: the request decides first; window order and screen order break ties.
    shown = rank_by_request(named, request, lambda e: e.name)[:MAX_LISTED]
    # Only "all" spans several windows. The other areas hold one window, named once by
    # the `window` field (active) or by the area itself (taskbar, desktop).
    text, listed = format_for_model(shown, screen=_bounds(monitors), group_by_window=area == "all")
    _last, _cleared_by = _LastList({e.id: e for e in shown}, _now()), None

    result: dict[str, Any] = {"area": area}
    if area == "active":
        result["window"] = next((e.app for e in picked if e.app), None)  # read before the list
    result["count"] = listed
    result["elements"] = text
    if not listed:
        result["note"] = (
            f"No named clickable elements in area '{area}'. Try another area "
            "(taskbar, desktop, all) or take a screenshot."
        )
    elif listed < len(named):
        result["note"] = (
            f"Showing {listed} of {len(named)} elements. If the one you need "
            "is missing, use a narrower area (taskbar, desktop) or take a screenshot."
        )
    return result


def _check_emergency_stop(monitors: list[Any]) -> None:
    """Uses module aliases (``_now``, ``_cursor_pos``) so unit tests can patch them."""
    t = _now()
    if t < mouse_safety._locked_until:
        raise PermissionError(
            f"Mouse control is paused for {mouse_safety._locked_until - t:.0f}s more (emergency stop). "
            "Tell the user, and do not retry."
        )
    if in_corner(*_cursor_pos(), monitors):
        mouse_safety._locked_until = t + CORNER_LOCK_SECONDS
        raise PermissionError(
            "The user pushed the mouse into a screen corner (emergency stop). Mouse control is "
            f"paused for {CORNER_LOCK_SECONDS:.0f}s. Stop and tell the user."
        )


def user_browser_in_front() -> int | None:
    """Window handle of the user's OWN browser when it is in front, else None."""
    front = _foreground()
    hwnd = front[0] if front else None
    return hwnd if _browser_kind(hwnd) == "user" else None


def remember_page_elements(elements: list[PageElement]) -> None:
    """Page elements another tool numbered (site_map's shown match): click takes them too."""
    _remember_page(elements, {})


def _remember_page(shown: list[PageElement], result: dict[str, Any]) -> dict[str, Any]:
    global _last, _cleared_by
    _last, _cleared_by = _LastList({e.id: e for e in shown}, _now()), None
    return result


def _resolve(element: int, monitors: list[Any]) -> UiElement | PageElement:
    if _last is None:
        if _cleared_by:
            raise LookupError(
                f"The element list was cleared by your last {_cleared_by} (the screen may have changed). "
                "Call list_elements, then use the new number."
            )
        raise LookupError("No element list yet. Call list_elements first, then use one of its numbers.")
    age = _now() - _last.taken_at
    if age > MAX_AGE_SECONDS:
        raise LookupError(
            f"The element list is {age:.0f}s old (limit {MAX_AGE_SECONDS:.0f}s). "
            "Call list_elements again first."
        )
    old = _last.elements.get(element)
    if old is None:
        raise LookupError(f"Element {element} is not in the latest list. Use a number from that list.")
    if isinstance(old, PageElement):
        return old  # page_control finds it again by its reference when it acts
    return _find_again(element, old, monitors)


def _find_again(element: int, old: UiElement, monitors: list[Any]) -> UiElement:
    """Rescan the desktop for `old`, so we act where it is NOW."""
    fresh = match_element(old, _scan(_bounds(monitors)))
    if fresh is None:
        raise LookupError(
            f"Element {element} ('{old.name}') has moved, closed or is now hidden. "
            "Call list_elements again."
        )
    x, y = fresh.center
    if not _on_a_monitor(x, y, monitors):
        raise ValueError(f"Element {element} ('{old.name}') is not on any monitor ({x}, {y}).")
    return fresh


def _check_rate() -> float:
    """Uses ``_now`` so unit tests can advance time without touching mouse_safety.now."""
    t = _now()
    times = mouse_safety._click_times
    times[:] = [c for c in times if t - c < 60.0]
    if times and t - times[-1] < MIN_CLICK_GAP:
        raise PermissionError(f"Too fast: wait at least {MIN_CLICK_GAP:g}s between clicks.")
    if len(times) >= MAX_CLICKS_PER_MINUTE:
        raise PermissionError(
            f"Click limit reached ({MAX_CLICKS_PER_MINUTE} per minute). Stop and tell the user."
        )
    return t


def move_mouse(element: int) -> dict[str, Any]:
    """Put the pointer on the centre of an element from the latest list. Never clicks."""
    monitors = _monitors()
    _check_emergency_stop(monitors)
    target = _resolve(element, monitors)
    if isinstance(target, PageElement):
        return page_control.highlight(target)
    x, y = target.center
    _set_cursor(x, y)
    return {"moved_to": target.name, "type": target.type, "window": target.app, "x": x, "y": y}


def click(
    element: int,
    button: str = "left",
    double: bool = False,
    request: str = "",
    approved: NeedsConfirmation | None = None,
) -> dict[str, Any]:
    """Move onto an element from the latest list and click it once (or double-click).

    A page element is clicked inside the page; ``request`` (the user's latest message)
    decides whether a cookie / consent button may be pressed. A risky element raises
    ``NeedsConfirmation``; ``approved`` is that question after the user's yes. Its element
    is then used (not the list, which may have aged while the user decided).
    """
    global _last, _cleared_by
    if button not in BUTTONS:
        raise ValueError(f"button must be one of {list(BUTTONS)}, got '{button}'")
    monitors = _monitors()
    _check_emergency_stop(monitors)
    now = _check_rate()
    if approved is None:
        target = _resolve(element, monitors)
    elif isinstance(approved.target, PageElement):
        target = approved.target  # page_control finds it again by its reference
    else:
        _focus(approved.target)  # the question took the foreground
        target = _find_again(element, approved.target, monitors)
    word = risky_word(target.name, web=isinstance(target, PageElement)) or ""
    if isinstance(target, PageElement):
        if approved is None:  # an approved click already passed this before it asked
            page_control.check_consent_click(target.name, request)
        consent = page_control.consent_choice(target.name) is not None  # answered: its form may submit
        result = page_control.click(
            target, button, double, check_code=not consent, name_word=word, approved=approved
        )
        mouse_safety.record_click(now)
        _last, _cleared_by = None, "click"
        return result
    if word and not (approved is not None and approved.covers(target.name, word)):
        raise NeedsConfirmation(
            target.name, word, target.app,
            f"'{target.name}' looks risky ('{word}'). Do not click it: ask the user to do this themselves.",
            target=target,
        )
    x, y = target.center
    _set_cursor(x, y)
    _click(button, 2 if double else 1)
    mouse_safety.record_click(now)
    _last, _cleared_by = None, "click"
    return {
        "clicked": target.name,
        "button": button,
        "double": double,
        "type": target.type,
        "window": target.app,
        "x": x,
        "y": y,
        "note": "The element list is now cleared. Call list_elements again before the next mouse action.",
    }


def type_text(element: int, text: str, submit: bool = False) -> dict[str, Any]:
    """Click into an input field from the latest list and paste ``text`` there.

    On a web page the field is filled inside the page; ``submit`` presses Enter, which
    is allowed only in web search fields.
    """
    global _last, _cleared_by
    if not text:
        raise ValueError("text must not be empty")
    if len(text) > MAX_TEXT:
        raise ValueError(f"text is too long ({len(text)} > {MAX_TEXT} characters)")
    monitors = _monitors()
    _check_emergency_stop(monitors)
    now = _check_rate()
    target = _resolve(element, monitors)
    if isinstance(target, PageElement):
        if target.type not in PAGE_TEXT_TYPES:
            raise ValueError(
                f"Element {element} ('{target.name}') is a {target.type}, not an input field. "
                "Pick an Edit, SearchBox or ComboBox element from the list."
            )
        result = page_control.type_into(target, text, submit)
        mouse_safety.record_click(now)
        _last, _cleared_by = None, "typing"
        return result
    if submit:
        raise ValueError("submit (Enter) works only in search fields on web pages. Call type_text without submit.")
    if target.type not in TEXT_TYPES:
        raise ValueError(
            f"Element {element} ('{target.name}') is a {target.type}, not an input field. "
            "Pick an Edit, ComboBox or Document element from the list."
        )
    if target.password:
        raise PermissionError("That is a password field. Never type passwords: ask the user to do it.")
    x, y = target.center
    _set_cursor(x, y)
    _click("left", 1)
    _paste(text)
    mouse_safety.record_click(now)
    _last, _cleared_by = None, "typing"
    return {
        "typed_into": target.name,
        "type": target.type,
        "window": target.app,
        "characters": len(text),
        "note": "Text pasted; Enter was not pressed. Call list_elements again before the next mouse action.",
    }


def _focus(element: UiElement) -> None:
    """Bring an element's window back to the front (the taskbar and desktop need none)."""
    if element.app not in ("taskbar", "desktop") and element.hwnd:
        _bring_to_front(element.hwnd)


def _bring_to_front(hwnd: int) -> None:  # pragma: no cover - needs Windows
    from desktop_ai_agent.input.windows import bring_to_front

    try:
        bring_to_front(hwnd)
    except OSError:
        pass  # the rescan then fails to find the element, so nothing is clicked


def _scan(bounds: tuple[int, int, int, int] | None) -> list[UiElement]:  # pragma: no cover
    from desktop_ai_agent.input.ui_elements import list_ui_elements

    return list_ui_elements(bounds=bounds)


def _z_order() -> list[int]:  # pragma: no cover - needs Windows
    from desktop_ai_agent.input.windows import z_order

    try:
        return z_order()
    except OSError:
        return []  # no order known: the list keeps screen order


def _browser_kind(hwnd: int | None) -> str | None:  # pragma: no cover - needs Windows
    return page_control.browser_kind(hwnd)


def _list_page(request: str, cloud: bool, handover_hwnd: int | None, strict: bool) -> Any:  # pragma: no cover
    return page_control.list_page(request, cloud, handover_hwnd, strict=strict)


def _foreground() -> tuple[int, str] | None:  # pragma: no cover
    import os

    from desktop_ai_agent.input.ui_elements import foreground_window

    return foreground_window(exclude_pid=os.getpid())
