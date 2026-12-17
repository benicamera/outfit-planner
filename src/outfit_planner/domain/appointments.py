"""Appointments: the occasions an outfit has to suit."""

from __future__ import annotations

from collections.abc import Iterable
from dataclasses import dataclass
from datetime import datetime

from outfit_planner.domain.errors import DomainError
from outfit_planner.domain.wardrobe import Formality


@dataclass(frozen=True)
class Appointment:
    title: str
    start: datetime
    end: datetime
    dress_code: Formality = Formality.CASUAL

    def __post_init__(self) -> None:
        if self.end < self.start:
            raise DomainError(f"appointment {self.title!r} ends before it starts")


def required_formality(appointments: Iterable[Appointment]) -> Formality:
    """The strictest dress code of the day; casual when there are no appointments."""
    return max((a.dress_code for a in appointments), default=Formality.CASUAL)
