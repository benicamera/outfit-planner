import pytest

from outfit_planner.domain.errors import DayNotFound, InvalidChoice, InvalidOutfit, UnknownItem
from outfit_planner.domain.outfit import Outfit
from outfit_planner.domain.wardrobe import Category, ItemId
from tests.application.conftest import World
from tests.builders import TODAY, item


def ids(*names: str) -> list[ItemId]:
    return [ItemId(n) for n in names]


def test_choosing_wears_one_of_the_current_outfits(world: World) -> None:
    curated = world.curate_day(TODAY)

    day = world.choose_outfit(TODAY, 2)

    assert day.worn == curated.current_round[2]
    assert day.chosen_index == 2
    assert world.suggestions.get(TODAY) == day


def test_choosing_outside_the_three_is_refused(world: World) -> None:
    curated = world.curate_day(TODAY)

    with pytest.raises(InvalidChoice):
        world.choose_outfit(TODAY, 3)
    assert world.suggestions.get(TODAY) == curated


def test_recording_another_outfit_replaces_the_choice(world: World) -> None:
    curated = world.curate_day(TODAY)
    world.choose_outfit(TODAY, 0)
    other = next(
        o
        for top in ("tee", "shirt", "sweater")
        for bottom in ("jeans", "chinos")
        if (o := Outfit(tuple(ids(top, bottom, "boots")))) not in curated.current_round
    )

    day = world.record_worn_outfit(TODAY, other.item_ids)

    assert day.worn == other
    assert day.chosen_index is None
    assert world.suggestions.get(TODAY) == day


def test_an_outfit_with_a_retired_item_can_be_recorded(world: World) -> None:
    world.curate_day(TODAY)
    world.stock([item("old-coat", Category.OUTERWEAR)])
    world.retire_item(ItemId("old-coat"))

    day = world.record_worn_outfit(TODAY, ids("tee", "jeans", "boots", "old-coat"))

    assert day.worn == Outfit(tuple(ids("tee", "jeans", "boots", "old-coat")))


def test_recording_an_unknown_item_is_refused(world: World) -> None:
    curated = world.curate_day(TODAY)

    with pytest.raises(UnknownItem):
        world.record_worn_outfit(TODAY, ids("tee", "jeans", "slippers"))
    assert world.suggestions.get(TODAY) == curated


def test_recording_an_unwearable_outfit_is_refused(world: World) -> None:
    curated = world.curate_day(TODAY)

    with pytest.raises(InvalidOutfit):
        world.record_worn_outfit(TODAY, ids("tee", "jeans"))
    assert world.suggestions.get(TODAY) == curated


def test_choosing_on_a_day_never_curated_is_refused(world: World) -> None:
    with pytest.raises(DayNotFound):
        world.choose_outfit(TODAY, 0)


def test_recording_on_a_day_never_curated_is_refused(world: World) -> None:
    with pytest.raises(DayNotFound):
        world.record_worn_outfit(TODAY, ids("tee", "jeans", "boots"))
