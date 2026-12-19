"""The appointment source when no calendar feed URL is set."""

from __future__ import annotations

from datetime import date

from outfit_planner.application.ports import SourceUnavailable
from outfit_planner.domain.context import Appointment


class NoCalendar:
    """Satisfies `AppointmentSource` by never knowing. Raising instead of answering with no
    appointments keeps an unknown day apart from a free one."""

    def appointments_on(self, day: date) -> list[Appointment]:
        raise SourceUnavailable("no calendar configured")
