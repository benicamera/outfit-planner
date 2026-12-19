from datetime import timedelta

import pytest

from outfit_planner.domain.errors import AlreadyWorn, InvalidChoice, NotEnoughOutfits
from outfit_planner.domain.outfit import Outfit
from outfit_planner.domain.suggestion import DailySuggestion
from outfit_planner.domain.wardrobe import Category, ItemId, WashCycle
from tests.builders import DAY, appointment, context, ids, item, wardrobe, weather

A = ids("tee", "jeans", "sneakers")
B = ids("sweater", "jeans", "boots")
C = ids("dress", "sneakers")
D = ids("dress", "boots", "coat")
E = ids("tee", "shorts", "sneakers")
F = ids("sweater", "shorts", "boots")


def outfits(*candidates: tuple[ItemId, ...]) -> list[Outfit]:
    return [Outfit(candidate) for candidate in candidates]


def test_start_keeps_the_first_three_valid_distinct_candidates_and_the_context() -> None:
    ctx = context(weather=weather(5, 10), appointments=[appointment("Lunch")])
    unknown_item = ids("tee", "jeans", "ghost-shoes")
    no_bottom = ids("tee", "sneakers")
    a_reordered = tuple(map(ItemId, ("sneakers", "jeans", "tee")))

    day = DailySuggestion.start(ctx, [A, unknown_item, no_bottom, a_reordered, B, C, D])

    assert list(day.current_round) == outfits(A, B, C)
    assert (day.day, day.weather, day.appointments, day.worn) == (
        ctx.day,
        ctx.weather,
        ctx.appointments,
        None,
    )


def test_start_skips_retired_items() -> None:
    items = [i for i in wardrobe() if i.id != "dress"] + [
        item("dress", Category.ONE_PIECE, retired=True)
    ]

    day = DailySuggestion.start(context(items), [C, A, B, E])

    assert list(day.current_round) == outfits(A, B, E)


def test_start_skips_items_in_the_wash() -> None:
    once = WashCycle(wears=1, days=2)
    items = [i for i in wardrobe() if i.id != "jeans"] + [item("jeans", Category.BOTTOM, wash=once)]
    offered = (Outfit(A), Outfit(B), Outfit(C))
    yesterday = DailySuggestion(DAY - timedelta(days=1), (offered,), None, None, Outfit(A))

    day = DailySuggestion.start(context(items, history=[yesterday]), [A, B, C, D, E])

    assert list(day.current_round) == outfits(C, D, E)


def test_start_fails_without_three_outfits() -> None:
    with pytest.raises(NotEnoughOutfits):
        DailySuggestion.start(context(), [A, B, A])


def worn_before(days_ago: int, worn: tuple[ItemId, ...]) -> DailySuggestion:
    round_ = (Outfit(E), Outfit(F), Outfit(D))
    return DailySuggestion(DAY - timedelta(days=days_ago), (round_,), None, None, Outfit(worn))


def test_a_round_holds_at_least_one_combination_never_worn() -> None:
    ctx = context(history=[worn_before(10, A), worn_before(11, B), worn_before(12, C)])

    day = DailySuggestion.start(ctx, [A, B, C, D])

    assert list(day.current_round) == outfits(A, B, D)


def test_an_outfit_worn_with_an_accessory_is_not_new_without_it() -> None:
    items = [*wardrobe(), item("scarf", Category.ACCESSORY)]
    with_scarf = ids("tee", "jeans", "sneakers", "scarf")
    ctx = context(items, history=[worn_before(10, with_scarf), worn_before(11, B)])

    day = DailySuggestion.start(ctx, [A, B, C, D])

    assert list(day.current_round) == outfits(A, B, C)


def test_a_round_repeats_worn_combinations_when_no_new_one_is_left() -> None:
    ctx = context(history=[worn_before(10, A), worn_before(11, B), worn_before(12, C)])

    day = DailySuggestion.start(ctx, [A, B, C])

    assert list(day.current_round) == outfits(A, B, C)


def test_reroll_adds_a_round_of_outfits_not_offered_that_day() -> None:
    day = DailySuggestion.start(context(), [A, B, C])

    rerolled = day.reroll(context(), [A, D, B, E, C, F])

    assert list(rerolled.current_round) == outfits(D, E, F)
    assert rerolled.rounds[0] == day.current_round
    assert rerolled.offered == frozenset(outfits(A, B, C, D, E, F))


def test_reroll_fails_when_the_wardrobe_has_no_three_new_outfits() -> None:
    day = DailySuggestion.start(context(), [A, B, C])

    with pytest.raises(NotEnoughOutfits):
        day.reroll(context(), [A, B, C, D, E])


def test_reroll_is_refused_once_something_is_worn() -> None:
    day = DailySuggestion.start(context(), [A, B, C]).choose(0)

    with pytest.raises(AlreadyWorn):
        day.reroll(context(), [D, E, F])


def test_choosing_wears_a_current_suggestion_and_can_change() -> None:
    day = DailySuggestion.start(context(), [A, B, C]).reroll(context(), [D, E, F])

    first = day.choose(0)
    changed = first.choose(2)

    assert (first.worn, first.chosen_index) == (Outfit(D), 0)
    assert (changed.worn, changed.chosen_index) == (Outfit(F), 2)
    assert changed.rejected == frozenset(outfits(A, B, C, D, E))


@pytest.mark.parametrize("index", [-1, 3])
def test_choice_outside_the_round_is_rejected(index: int) -> None:
    day = DailySuggestion.start(context(), [A, B, C])

    with pytest.raises(InvalidChoice):
        day.choose(index)


def test_wearing_something_else_rejects_every_suggestion() -> None:
    day = DailySuggestion.start(context(), [A, B, C]).wear(Outfit(E))

    assert (day.worn, day.chosen_index) == (Outfit(E), None)
    assert day.rejected == frozenset(outfits(A, B, C))
