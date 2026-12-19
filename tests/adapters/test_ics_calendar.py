import socket
import threading
import time
from collections.abc import Iterator
from datetime import date, datetime, timedelta
from zoneinfo import ZoneInfo

import pytest

from outfit_planner.adapters.outbound.calendar.ics_feed import (
    MAX_FEED_BYTES,
    IcsCalendar,
    parse_appointments,
)
from outfit_planner.application.ports import SourceUnavailable
from outfit_planner.domain.context import Appointment
from outfit_planner.domain.errors import InvalidSettings
from outfit_planner.domain.wardrobe import DressCode
from tests.adapters.fake_feed import FakeFeed, calendar, running
from tests.builders import DAY

BERLIN = ZoneInfo("Europe/Berlin")
NEW_YORK = ZoneInfo("America/New_York")


def at(hour: int, minute: int = 0, day: date = DAY, tz: ZoneInfo = BERLIN) -> datetime:
    return datetime(day.year, day.month, day.day, hour, minute, tzinfo=tz)


@pytest.fixture(autouse=True)
def no_proxy(monkeypatch: pytest.MonkeyPatch) -> None:
    """The servers here are local, so a proxy set in the environment must not see them."""
    monkeypatch.setenv("no_proxy", "*")


@pytest.fixture
def feed() -> Iterator[FakeFeed]:
    with running() as fake:
        yield fake


def test_a_recurring_event_happens_on_each_day_but_its_exceptions() -> None:
    standup = calendar("""
SUMMARY:Standup
DTSTART;TZID=Europe/Berlin:20261201T090000
DTEND;TZID=Europe/Berlin:20261201T091500
RRULE:FREQ=DAILY
EXDATE;TZID=Europe/Berlin:20261218T090000
""")

    assert parse_appointments(standup, DAY, BERLIN) == [Appointment("Standup", at(9), at(9, 15))]
    assert parse_appointments(standup, DAY + timedelta(days=1), BERLIN) == []


def test_a_moved_or_cancelled_occurrence_follows_its_override() -> None:
    standup = calendar(
        """
UID:standup
SUMMARY:Standup
DTSTART;TZID=Europe/Berlin:20261201T090000
DTEND;TZID=Europe/Berlin:20261201T091500
RRULE:FREQ=DAILY
""",
        """
UID:standup
RECURRENCE-ID;TZID=Europe/Berlin:20261217T090000
SUMMARY:Standup, moved
DTSTART;TZID=Europe/Berlin:20261217T140000
DTEND;TZID=Europe/Berlin:20261217T141500
""",
        """
UID:standup
RECURRENCE-ID;TZID=Europe/Berlin:20261218T090000
SUMMARY:Standup
STATUS:CANCELLED
DTSTART;TZID=Europe/Berlin:20261218T090000
DTEND;TZID=Europe/Berlin:20261218T091500
""",
    )

    assert parse_appointments(standup, DAY, BERLIN) == [
        Appointment("Standup, moved", at(14), at(14, 15))
    ]
    assert parse_appointments(standup, DAY + timedelta(days=1), BERLIN) == []


def test_an_all_day_event_runs_from_midnight_to_midnight() -> None:
    holiday = calendar("SUMMARY:Holiday\nDTSTART;VALUE=DATE:20261217")

    [appointment] = parse_appointments(holiday, DAY, BERLIN)

    assert (appointment.start, appointment.end) == (at(0), at(0, day=DAY + timedelta(days=1)))


def test_an_event_without_an_end_takes_no_time() -> None:
    call = calendar("SUMMARY:Call\nDTSTART:20261217T110000Z")

    [appointment] = parse_appointments(call, DAY, BERLIN)

    assert (appointment.start, appointment.end) == (at(12), at(12))


def test_times_are_converted_to_the_users_time_zone() -> None:
    evening_in_new_york = calendar("""
SUMMARY:Late call
DTSTART;TZID=America/New_York:20261216T200000
DTEND;TZID=America/New_York:20261216T210000
""")

    [on_the_day] = parse_appointments(evening_in_new_york, DAY, BERLIN)

    assert (on_the_day.start, on_the_day.end) == (at(2), at(3))
    assert on_the_day.start.utcoffset() == timedelta(hours=1)
    assert parse_appointments(evening_in_new_york, DAY, NEW_YORK) == []


def test_an_event_without_a_time_zone_is_in_the_users_time_zone() -> None:
    floating = calendar("SUMMARY:Lunch\nDTSTART:20261217T123000\nDTEND:20261217T133000")

    [lunch] = parse_appointments(floating, DAY, NEW_YORK)

    assert (lunch.start, lunch.end) == (at(12, 30, tz=NEW_YORK), at(13, 30, tz=NEW_YORK))


@pytest.mark.skipif(not hasattr(time, "tzset"), reason="the local zone is set through TZ")
def test_without_a_time_zone_the_machines_local_time_is_used(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    meeting = calendar("SUMMARY:Meeting\nDTSTART:20261217T150000Z\nDTEND:20261217T160000Z")
    monkeypatch.setenv("TZ", "America/New_York")
    time.tzset()
    try:
        [appointment] = parse_appointments(meeting, DAY, None)
    finally:
        monkeypatch.undo()
        time.tzset()

    assert appointment.start == at(10, tz=NEW_YORK)
    assert appointment.start.utcoffset() == timedelta(hours=-5)


def test_an_event_over_several_days_is_on_each_of_them() -> None:
    conference = calendar("""
SUMMARY:Conference
DTSTART;TZID=Europe/Berlin:20261216T180000
DTEND;TZID=Europe/Berlin:20261218T120000
""")

    for day in (DAY - timedelta(days=1), DAY, DAY + timedelta(days=1)):
        [appointment] = parse_appointments(conference, day, BERLIN)
        assert appointment == Appointment(
            "Conference", at(18, day=DAY - timedelta(days=1)), at(12, day=DAY + timedelta(days=1))
        )


def test_events_that_end_at_midnight_or_start_at_the_next_are_not_on_the_day() -> None:
    edges = calendar(
        "SUMMARY:Before\nDTSTART;TZID=Europe/Berlin:20261216T230000\n"
        "DTEND;TZID=Europe/Berlin:20261217T000000",
        "SUMMARY:After\nDTSTART;TZID=Europe/Berlin:20261218T000000\n"
        "DTEND;TZID=Europe/Berlin:20261218T010000",
        "SUMMARY:Yesterday\nDTSTART;VALUE=DATE:20261216",
    )

    assert parse_appointments(edges, DAY, BERLIN) == []


def test_a_cancelled_event_is_left_out() -> None:
    feed = calendar(
        "SUMMARY:Dinner\nDTSTART:20261217T180000Z\nDTEND:20261217T200000Z\nSTATUS:CANCELLED",
        "SUMMARY:Gym\nDTSTART:20261217T060000Z\nDTEND:20261217T070000Z\nSTATUS:CONFIRMED",
    )

    assert [each.title for each in parse_appointments(feed, DAY, BERLIN)] == ["Gym"]


def test_appointments_come_earliest_first_with_their_place() -> None:
    feed = calendar(
        "SUMMARY:Dinner\nDTSTART:20261217T180000Z\nDTEND:20261217T200000Z\nLOCATION:",
        "SUMMARY:Dentist\nDTSTART:20261217T080000Z\nDTEND:20261217T090000Z\n"
        "LOCATION:Praxis Dr. Weiß\\, Berlin",
    )

    assert parse_appointments(feed, DAY, BERLIN) == [
        Appointment("Dentist", at(9), at(10), location="Praxis Dr. Weiß, Berlin"),
        Appointment("Dinner", at(19), at(21)),
    ]


@pytest.mark.parametrize(
    ("description", "dress_code"),
    [
        ("Dress code: smart casual", DressCode.SMART_CASUAL),
        ("dress code: Smart_Casual", DressCode.SMART_CASUAL),
        ("DRESS CODE:smart-casual ", DressCode.SMART_CASUAL),
        ("Agenda\\nDress code: formal\\nBring a gift", DressCode.FORMAL),
        ("Dress code: black tie", None),
        ("Wear something nice", None),
    ],
)
def test_a_dress_code_line_in_the_description_marks_the_dress_code(
    description: str, dress_code: DressCode | None
) -> None:
    party = calendar(
        f"SUMMARY:Party\nDTSTART:20261217T190000Z\nDTEND:20261217T230000Z\nDESCRIPTION:{description}"
    )

    [appointment] = parse_appointments(party, DAY, BERLIN)

    assert appointment.dress_code == dress_code


@pytest.mark.parametrize(
    "ics",
    [
        b"",
        b"<html><body>Sign in to see this calendar</body></html>",
        calendar("SUMMARY:No start"),
        calendar("SUMMARY:Bad rule\nDTSTART:20261201T090000Z\nRRULE:FREQ=SOMETIMES"),
        calendar("SUMMARY:Bad start\nDTSTART:tomorrow"),
    ],
    ids=["empty", "html", "no start", "bad rule", "bad start"],
)
def test_a_broken_feed_is_unavailable(ics: bytes) -> None:
    with pytest.raises(SourceUnavailable):
        parse_appointments(ics, DAY, BERLIN)


def test_the_feed_is_fetched_from_its_url(feed: FakeFeed) -> None:
    feed.body = calendar("SUMMARY:Dentist\nDTSTART:20261217T080000Z\nDTEND:20261217T090000Z")

    appointments = IcsCalendar(feed.url, BERLIN).appointments_on(DAY)

    assert appointments == [Appointment("Dentist", at(9), at(10))]
    assert feed.paths == ["/calendar/private-token/basic.ics"]


def test_a_refusal_is_unavailable_and_keeps_the_url_secret(feed: FakeFeed) -> None:
    feed.status = 404
    feed.body = b"Not Found"

    with pytest.raises(SourceUnavailable) as raised:
        IcsCalendar(feed.url, BERLIN).appointments_on(DAY)

    assert "private-token" not in str(raised.value)


def test_a_feed_over_the_limit_is_refused(feed: FakeFeed) -> None:
    body = calendar("SUMMARY:Dentist\nDTSTART:20261217T080000Z")
    feed.body = body + b"\n" * (MAX_FEED_BYTES + 1 - len(body))

    with pytest.raises(SourceUnavailable):
        IcsCalendar(feed.url, BERLIN).appointments_on(DAY)


def test_a_webcal_url_is_fetched_over_https() -> None:
    first_bytes: list[bytes] = []
    with socket.socket() as server:
        server.bind(("127.0.0.1", 0))
        server.listen()
        port: int = server.getsockname()[1]

        def record() -> None:
            connection, _ = server.accept()
            with connection:
                first_bytes.append(connection.recv(1))

        listener = threading.Thread(target=record, daemon=True)
        listener.start()

        with pytest.raises(SourceUnavailable):
            IcsCalendar(f"webcal://127.0.0.1:{port}/basic.ics", BERLIN, 1).appointments_on(DAY)
        listener.join(1)

    assert first_bytes == [b"\x16"], "a TLS handshake starts with a handshake record"


@pytest.mark.parametrize(
    "url",
    [
        "ftp://example.com/private-token.ics",
        "private-token.ics",
        "https://",
        "http://[private-token",
    ],
)
def test_a_url_that_is_not_a_web_or_webcal_url_is_refused(url: str) -> None:
    with pytest.raises(InvalidSettings) as raised:
        IcsCalendar(url, BERLIN)

    assert "private-token" not in str(raised.value)
