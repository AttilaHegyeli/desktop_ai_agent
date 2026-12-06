"""Risky clicks: what a handler raises when only the user may allow one.

Pure data, no OS access. The click code raises ``NeedsConfirmation``; the executor asks
the user and, only after a yes, runs the same click again with the object as approval.
The model can neither raise one nor pass one in.
"""
from __future__ import annotations

from dataclasses import dataclass
from typing import Any

# Answers of the "ask the user" callback.
YES = "yes"
NO = "no"
LATER = "later"  # not answered (popup timed out, phone call): ask in the chat instead

CONFIRM_REPLIES = frozenset({"yes", "confirm"})  # the WHOLE chat message, nothing else
PENDING_SECONDS = 120.0  # how long a question asked in the chat stays valid


@dataclass(eq=False)
class NeedsConfirmation(PermissionError):
    """A click that looks risky.

    It is a PermissionError, so with nobody to ask it is refused with ``message``.
    """

    name: str  # the element's name
    word: str  # the risky word found
    place: str  # site or window title, for the question
    message: str  # the refusal sent to the model when the user cannot be asked
    target: Any = None  # the element itself, so an approval can find it again
    address: str = ""  # web pages: the page the question was about

    def __post_init__(self) -> None:
        super().__init__(self.message)

    @property
    def question(self) -> str:
        where = f" in {self.place}" if self.place else ""
        return f'Click "{self.name}"{where}?'

    def covers(self, name: str, word: str) -> bool:
        """Does a yes to this question allow clicking `name` flagged with `word`?"""
        return name == self.name and word == self.word


def is_confirmation(text: str) -> bool:
    return (text or "").strip().strip(".!,").strip().casefold() in CONFIRM_REPLIES
