import pytest

from outfit_planner.bootstrap import CALENDAR_URL_VARIABLE


@pytest.fixture(autouse=True)
def no_calendar(monkeypatch: pytest.MonkeyPatch) -> None:
    """A calendar URL set in the developer's shell must not send the tests to their calendar."""
    monkeypatch.delenv(CALENDAR_URL_VARIABLE, raising=False)
