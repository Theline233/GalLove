from __future__ import annotations

from dataclasses import dataclass


@dataclass(frozen=True)
class ChatLine:
    """A single bubble in display order. Never use a screen position as uid."""

    role: str  # "her" | "me"
    text: str
    uid: str = ""


class ReadUnavailable(Exception):
    """Temporary reader failure. Messages must be safe to show without chat data."""


class CaptureDenied(ReadUnavailable):
    """Do not retry an OS denial without a new user-authorized session."""
