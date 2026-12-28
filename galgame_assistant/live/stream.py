"""Turn successive views of one conversation into new, incoming turns."""

from __future__ import annotations

import unicodedata
from dataclasses import dataclass

from .types import ChatLine


@dataclass(frozen=True)
class Turn:
    revision: int
    history: tuple[ChatLine, ...]
    incoming: tuple[ChatLine, ...]

    @property
    def text(self) -> str:
        return "\n".join(line.text for line in self.incoming)


def _matches(a: ChatLine, b: ChatLine) -> bool:
    if a.role != b.role:
        return False
    if a.uid and b.uid:
        return a.uid == b.uid

    # Chinese OCR may add spaces or change punctuation width across resizes.
    def normalized(text: str) -> str:
        return "".join(unicodedata.normalize("NFKC", text).split())

    return normalized(a.text) == normalized(b.text)


def appended(
    previous: tuple[ChatLine, ...], current: tuple[ChatLine, ...]
) -> tuple[ChatLine, ...] | None:
    """Locate the previous tail, even if the viewport lost/gained rows at its top.

    None means no common tail: a history scroll, unreliable OCR, or a completely
    displaced viewport. Never treat such a page as a batch of new messages.
    """
    if not previous:
        return current
    if not current:
        return None
    if previous == current:
        return ()

    # Prefer the longest matching run. In a tie, a later anchor avoids falsely
    # replaying identical messages when the window grows upward.
    best = (0, 0)
    for end in range(1, len(current) + 1):
        run = 0
        while run < min(end, len(previous)) and _matches(previous[-1 - run], current[end - 1 - run]):
            run += 1
        if run:
            best = max(best, (run, end))
    return current[best[1]:] if best[0] else None


class ChatStream:
    """Only tracks messages observed after binding. All times are monotonic."""

    def __init__(self, quiet_seconds: float = 1.5):
        self.quiet_seconds = quiet_seconds
        self.revision = 0
        self._anchor: tuple[ChatLine, ...] | None = None
        self._recent: tuple[ChatLine, ...] = ()
        self._pending = 0
        self._due = 0.0
        self.aligned = False

    def observe(self, lines: tuple[ChatLine, ...], now: float) -> None:
        page = lines[-32:]
        if self._anchor is None:
            # Existing visible messages are only anchors, not AI context.
            self._anchor = page
            self.aligned = True
            return

        delta = appended(self._anchor, page)
        if (delta == () and self._recent and len(page) > len(self._anchor)
                and all(_matches(self._recent[-1], row) for row in page)):
            # Extra copies of an already observed, post-bind message may be
            # coalesced. Never choose an earlier repeated anchor across a gap.
            delta = page[len(self._anchor):]
        self.aligned = delta is not None
        if delta is None:
            return
        self._anchor = page
        if not delta:
            return

        self.revision += 1
        self._recent = (self._recent + delta)[-16:]
        for line in delta:
            # A real outgoing bubble, not a click or a paste, ends the turn.
            self._pending = min(16, self._pending + 1) if line.role == "her" else 0
        self._due = now + self.quiet_seconds

    @property
    def pending(self) -> int:
        return self._pending

    def ready(self, now: float) -> Turn | None:
        if not self.aligned or not self._pending or now < self._due:
            return None
        return Turn(
            self.revision,
            self._recent[:-self._pending][-8:],
            self._recent[-self._pending:],
        )

    def presented(self, revision: int) -> None:
        if revision == self.revision:
            self._pending = 0
