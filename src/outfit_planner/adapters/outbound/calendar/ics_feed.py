"""The day's appointments from a calendar's private ICS feed (iCalendar, RFC 5545), the link
that Google Calendar, Outlook and iCloud give to subscribe to a calendar."""

from __future__ import annotations

import re
import urllib.parse
from datetime import date, datetime, time, timedelta, tzinfo

import recurring_ical_events
from icalendar import Calendar

from outfit_planner.adapters.outbound.http_fetch import fetch
from outfit_planner.application.ports import SourceUnavailable
from outfit_planner.domain.context import Appointment
from outfit_planner.domain.errors import InvalidSettings
from outfit_planner.domain.wardrobe import DressCode

SOURCE = "the calendar feed"
MAX_FEED_BYTES = 20 * 1024 * 1024
"""A calendar of many years is a few megabytes, so anything near this is not a calendar."""
SCHEMES = {"https": "https", "http": "http", "webcal": "https"}
"""The schemes a feed URL may have, and the one it is fetched with."""
DRESS_CODE_LINE = re.compile(r"^\s*dress code:(.*)$", re.IGNORECASE | re.MULTILINE)


class IcsCalendar:
    """Satisfies `AppointmentSource`. The URL is a secret, because it grants read access to the
    calendar, so no message names it. `tz` is the user's time zone, or None for the machine's
    local time."""

    def __init__(self, url: str, tz: tzinfo | None, timeout_s: float = 20) -> None:
        try:
            parts = urllib.parse.urlsplit(url)
        except ValueError:
            parts = None
        if parts is None or parts.scheme.lower() not in SCHEMES or not parts.hostname:
            raise InvalidSettings("the calendar URL must start with https://, http:// or webcal://")
        self.url = urllib.parse.urlunsplit(parts._replace(scheme=SCHEMES[parts.scheme.lower()]))
        self.tz = tz
        self.timeout_s = timeout_s

    def appointments_on(self, day: date) -> list[Appointment]:
        feed = fetch(self.url, SOURCE, self.timeout_s, MAX_FEED_BYTES)
        return parse_appointments(feed, day, self.tz)


def parse_appointments(ics: bytes, day: date, tz: tzinfo | None) -> list[Appointment]:
    """The events that overlap `day` in `tz` (None for the machine's local time), recurring
    ones expanded and cancelled ones left out, earliest first, with their times in `tz`. An
    all-day event runs from midnight to midnight.

    Raises `SourceUnavailable` when the feed is broken. The parsers raise `ValueError`,
    `KeyError`, `TypeError`, `AttributeError` or `OverflowError` on a malformed feed, so any
    error they raise means that."""
    window = (_in_zone(day, tz), _in_zone(day + timedelta(days=1), tz))
    try:
        events = recurring_ical_events.of(Calendar.from_ical(ics)).between(*window)
        appointments = [
            Appointment(
                title=str(event.get("SUMMARY", "")).strip(),
                start=_in_zone(event.decoded("DTSTART"), tz),
                end=_in_zone(event.decoded("DTEND"), tz),
                location=str(event.get("LOCATION", "")).strip() or None,
                dress_code=_dress_code(str(event.get("DESCRIPTION", ""))),
            )
            for event in events
            if str(event.get("STATUS", "")).upper() != "CANCELLED"
        ]
    except Exception as error:
        raise SourceUnavailable(f"{SOURCE} is not a valid calendar: {error}") from error
    return sorted(appointments, key=lambda appointment: appointment.start)


def _in_zone(value: date, tz: tzinfo | None) -> datetime:
    """`value` as a time in `tz`. A date is its midnight, and a time without a zone, a
    floating time in RFC 5545, is a time in `tz`."""
    moment = value if isinstance(value, datetime) else datetime.combine(value, time())
    return (moment if moment.tzinfo else moment.replace(tzinfo=tz)).astimezone(tz)


def _dress_code(description: str) -> DressCode | None:
    """The dress code that a line such as `Dress code: smart casual` names, if it is one."""
    line = DRESS_CODE_LINE.search(description)
    name = "" if line is None else re.sub(r"[\s_-]+", "_", line.group(1).strip()).upper()
    return DressCode.__members__.get(name)
