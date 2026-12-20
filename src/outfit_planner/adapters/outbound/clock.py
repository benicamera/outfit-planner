"""Today's date and the current moment from the system clock."""

from __future__ import annotations

from datetime import UTC, date, datetime
from zoneinfo import ZoneInfo


class SystemClock:
    """Satisfies `Clock`: today in `timezone`, or in the machine's local time when None."""

    def __init__(self, timezone: str | None) -> None:
        self.zone = None if timezone is None else ZoneInfo(timezone)

    def today(self) -> date:
        return datetime.now(self.zone).date()

    def now(self) -> datetime:
        return datetime.now(UTC)
