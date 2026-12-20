import pytest

from outfit_planner.application.curate_day import CurateDay
from outfit_planner.application.wear import ChooseOutfit, RecordWornOutfit, UndoChoice
from outfit_planner.domain.errors import DayNotFound, InvalidOutfit, ItemNotFound, NothingToUndo
from outfit_planner.domain.outfit import Outfit
from outfit_planner.domain.wardrobe import ItemId
from tests.builders import DAY, ids, wardrobe
from tests.fakes import (
    FixedClock,
    InMemorySuggestions,
    InMemoryWardrobe,
    ScriptedCurator,
    StaticAppointments,
    StaticWeather,
)

A = ids("tee", "jeans", "sneakers")
B = ids("sweater", "jeans", "boots")
C = ids("dress", "sneakers")


@pytest.fixture
def repos() -> tuple[InMemorySuggestions, InMemoryWardrobe]:
    suggestions, items = InMemorySuggestions(), InMemoryWardrobe(wardrobe())
    curate = CurateDay(
        items,
        suggestions,
        StaticWeather(None),
        StaticAppointments(),
        ScriptedCurator([A, B, C]),
        FixedClock(DAY),
    )
    curate(DAY)
    return suggestions, items


def test_choosing_saves_the_worn_suggestion(
    repos: tuple[InMemorySuggestions, InMemoryWardrobe],
) -> None:
    suggestions, _ = repos

    ChooseOutfit(suggestions)(DAY, 1)

    saved = suggestions.get(DAY)
    assert saved is not None
    assert (saved.worn, saved.chosen_index) == (Outfit(B), 1)


def test_recording_another_outfit_saves_it_even_with_retired_items(
    repos: tuple[InMemorySuggestions, InMemoryWardrobe],
) -> None:
    suggestions, items = repos
    [coat] = items.get_many([ItemId("coat")])
    items.save(coat.retire())

    RecordWornOutfit(suggestions, items)(DAY, ids("dress", "boots", "coat"))

    saved = suggestions.get(DAY)
    assert saved is not None
    assert (saved.worn, saved.chosen_index) == (Outfit(ids("dress", "boots", "coat")), None)


def test_recording_an_unwearable_outfit_is_rejected(
    repos: tuple[InMemorySuggestions, InMemoryWardrobe],
) -> None:
    suggestions, items = repos

    with pytest.raises(InvalidOutfit):
        RecordWornOutfit(suggestions, items)(DAY, ids("tee", "sneakers"))


def test_recording_an_unknown_item_is_rejected(
    repos: tuple[InMemorySuggestions, InMemoryWardrobe],
) -> None:
    suggestions, items = repos

    with pytest.raises(ItemNotFound):
        RecordWornOutfit(suggestions, items)(DAY, ids("tee", "jeans", "slippers"))


def test_undoing_the_choice_saves_the_day_unsettled(
    repos: tuple[InMemorySuggestions, InMemoryWardrobe],
) -> None:
    suggestions, items = repos
    RecordWornOutfit(suggestions, items)(DAY, ids("dress", "boots", "coat"))

    UndoChoice(suggestions)(DAY)

    saved = suggestions.get(DAY)
    assert saved is not None
    assert saved.worn is None
    with pytest.raises(NothingToUndo):
        UndoChoice(suggestions)(DAY)


def test_wearing_needs_a_curated_day() -> None:
    with pytest.raises(DayNotFound):
        ChooseOutfit(InMemorySuggestions())(DAY, 0)
    with pytest.raises(DayNotFound):
        UndoChoice(InMemorySuggestions())(DAY)
