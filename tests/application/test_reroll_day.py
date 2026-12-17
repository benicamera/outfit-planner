import pytest

from outfit_planner.domain.errors import AlreadyWorn, DayNotFound
from tests.application.conftest import FORECAST, MEETING, World
from tests.builders import TODAY, appointment, weather


def test_rerolling_adds_three_outfits_not_offered_that_day(world: World) -> None:
    first = world.curate_day(TODAY)

    day = world.reroll_day(TODAY)

    assert day.rounds[0] == first.current_round
    assert len(set(day.current_round)) == 3
    assert not set(day.current_round) & set(first.current_round)
    assert world.suggestions.get(TODAY) == day


def test_rerolling_reuses_the_days_weather_and_appointments_without_fetching(
    world: World,
) -> None:
    world.curate_day(TODAY)
    world.weather.weather = weather(30, 35)
    world.appointments.appointments = [appointment("Wedding")]
    world.weather.requested.clear()
    world.appointments.requested.clear()

    day = world.reroll_day(TODAY)

    assert (day.weather, day.appointments) == (FORECAST, (MEETING,))
    rerolled_for = world.curator.contexts[-1]
    assert (rerolled_for.weather, rerolled_for.appointments) == (FORECAST, (MEETING,))
    assert world.weather.requested == world.appointments.requested == []


def test_rerolling_is_refused_once_an_outfit_is_chosen(world: World) -> None:
    world.curate_day(TODAY)
    chosen = world.choose_outfit(TODAY, 0)

    with pytest.raises(AlreadyWorn):
        world.reroll_day(TODAY)
    assert world.suggestions.get(TODAY) == chosen


def test_rerolling_a_day_never_curated_is_refused(world: World) -> None:
    with pytest.raises(DayNotFound):
        world.reroll_day(TODAY)
