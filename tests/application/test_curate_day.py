from datetime import timedelta

import pytest

from outfit_planner.application.curate_day import HISTORY_DAYS
from outfit_planner.domain.errors import NotEnoughOutfits
from outfit_planner.domain.outfit import Outfit
from outfit_planner.domain.wardrobe import Category, ItemId
from tests.application.conftest import FORECAST, MEETING, World
from tests.builders import TODAY, item, outfit, past_day, weather


def test_curates_three_outfits_from_the_wardrobe_and_saves_the_day(world: World) -> None:
    day = world.curate_day(TODAY)

    assert len(set(day.current_round)) == 3
    wardrobe = {i.id: i for i in world.wardrobe.list_active()}
    for suggested in day.current_round:
        assert Outfit.compose(wardrobe[i] for i in suggested.item_ids) == suggested
    assert world.suggestions.get(TODAY) == day


def test_the_day_records_the_weather_and_appointments_it_was_curated_for(world: World) -> None:
    day = world.curate_day(TODAY)

    assert (day.weather, day.appointments) == (FORECAST, (MEETING,))
    assert world.weather.requested == world.appointments.requested == [TODAY]


def test_a_curated_day_is_returned_as_saved_without_curating_again(world: World) -> None:
    first = world.curate_day(TODAY)
    world.weather.weather = weather(30, 35)

    again = world.curate_day(TODAY)

    assert again == first
    assert world.weather.requested == [TODAY]
    assert len(world.curator.contexts) == 1


def test_without_weather_the_day_is_curated_and_records_none(world: World) -> None:
    world.weather.available = False

    day = world.curate_day(TODAY)

    assert day.weather is None
    assert day.appointments == (MEETING,)
    assert world.suggestions.get(TODAY) == day


def test_without_appointments_the_day_is_curated_and_records_none(world: World) -> None:
    world.appointments.available = False

    day = world.curate_day(TODAY)

    assert day.appointments is None
    assert day.weather == FORECAST


def test_the_curator_sees_the_recent_days_most_recent_first(world: World) -> None:
    days_ago = [1, 3, HISTORY_DAYS, HISTORY_DAYS + 1]
    for n in days_ago:
        world.suggestions.save(past_day(TODAY - timedelta(days=n)))
    world.suggestions.save(past_day(TODAY + timedelta(days=1)))

    world.curate_day(TODAY)

    seen = [s.day for s in world.curator.contexts[0].history]
    assert seen == [TODAY - timedelta(days=n) for n in (1, 3, HISTORY_DAYS)]


def test_yesterdays_outfit_is_not_suggested_today(world: World) -> None:
    worn = outfit("tee", "jeans", "sneakers")
    world.suggestions.save(past_day(TODAY - timedelta(days=1), offered=[worn], worn=worn))

    assert worn not in world.curate_day(TODAY).current_round


def test_a_retired_item_is_not_suggested(world: World) -> None:
    world.retire_item(ItemId("sneakers"))

    day = world.curate_day(TODAY)

    assert all("sneakers" not in suggested.item_ids for suggested in day.current_round)
    assert "sneakers" not in {i.id for i in world.curator.contexts[0].wardrobe}


def test_a_wardrobe_without_three_outfits_saves_nothing() -> None:
    small = World()
    small.stock(
        [
            item("tee", Category.TOP),
            item("shirt", Category.TOP),
            item("jeans", Category.BOTTOM),
            item("sneakers", Category.SHOES),
        ]
    )

    with pytest.raises(NotEnoughOutfits):
        small.curate_day(TODAY)
    assert small.suggestions.get(TODAY) is None
