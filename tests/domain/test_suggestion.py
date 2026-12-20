from datetime import timedelta

import pytest

from outfit_planner.domain.errors import (
    AlreadyWorn,
    DomainError,
    InvalidChoice,
    NotEnoughOutfits,
    NothingToUndo,
)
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
G = ids("tee", "jeans", "boots")
H = ids("sweater", "jeans", "sneakers")
J = ids("dress", "boots")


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


def test_start_offers_the_outfits_there_are_when_there_are_fewer_than_three() -> None:
    day = DailySuggestion.start(context(), [A, B, A])

    assert list(day.current_round) == outfits(A, B)


def test_start_fails_without_a_single_outfit() -> None:
    with pytest.raises(NotEnoughOutfits):
        DailySuggestion.start(context(), [ids("tee", "jeans"), ids("tee", "jeans", "ghost")])


def test_reroll_adds_a_round_of_outfits_not_offered_that_day() -> None:
    day = DailySuggestion.start(context(), [A, B, C])

    rerolled = day.reroll(context(), [A, D, B, E, C, F])

    assert list(rerolled.current_round) == outfits(D, E, F)
    assert rerolled.rounds[0] == day.current_round
    assert rerolled.offered == frozenset(outfits(A, B, C, D, E, F))


def test_reroll_offers_the_last_new_outfits_however_few() -> None:
    day = DailySuggestion.start(context(), [A, B, C])

    rerolled = day.reroll(context(), [A, B, C, D, E])

    assert list(rerolled.current_round) == outfits(D, E)


def test_reroll_fails_once_every_outfit_was_offered() -> None:
    day = DailySuggestion.start(context(), [A, B, C]).reroll(context(), [D])

    with pytest.raises(NotEnoughOutfits):
        day.reroll(context(), [A, B, C, D])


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


def test_a_round_of_two_offers_no_third_choice() -> None:
    day = DailySuggestion.start(context(), [A, B])

    assert day.choose(1).worn == Outfit(B)
    with pytest.raises(InvalidChoice):
        day.choose(2)


@pytest.mark.parametrize("size", [0, 4])
def test_a_round_holds_one_to_three_outfits(size: int) -> None:
    round_ = tuple(outfits(A, B, C, D)[:size])

    with pytest.raises(DomainError):
        DailySuggestion(DAY, (round_,), None, None)


def test_wearing_something_else_rejects_every_suggestion() -> None:
    day = DailySuggestion.start(context(), [A, B, C]).wear(Outfit(E))

    assert (day.worn, day.chosen_index) == (Outfit(E), None)
    assert day.rejected == frozenset(outfits(A, B, C))


def test_undoing_the_choice_unsettles_the_day_so_it_can_be_rerolled() -> None:
    day = DailySuggestion.start(context(), [A, B, C]).choose(1)

    undone = day.undo_choice()

    assert (undone.worn, undone.chosen_index) == (None, None)
    assert undone.rounds == day.rounds
    assert list(undone.reroll(context(), [D, E, F]).current_round) == outfits(D, E, F)


def test_undoing_the_choice_forgets_an_outfit_that_was_not_suggested() -> None:
    day = DailySuggestion.start(context(), [A, B, C]).wear(Outfit(E))

    assert day.undo_choice().worn is None


def test_undoing_a_choice_needs_something_worn() -> None:
    day = DailySuggestion.start(context(), [A, B, C])

    with pytest.raises(NothingToUndo):
        day.undo_choice()


def test_undoing_a_reroll_shows_the_round_before_and_keeps_what_was_offered() -> None:
    day = DailySuggestion.start(context(), [A, B, C]).reroll(context(), [D, E, F])

    undone = day.undo_reroll()

    assert list(undone.current_round) == outfits(A, B, C)
    assert undone.rounds == (day.rounds[0],)
    assert undone.offered == frozenset(outfits(A, B, C, D, E, F))
    assert undone.choose(0).rejected == frozenset(outfits(B, C, D, E, F))


def test_a_reroll_after_an_undo_draws_past_the_withdrawn_round_and_undoes_back() -> None:
    day = DailySuggestion.start(context(), [A, B, C]).reroll(context(), [D, E, F])

    again = day.undo_reroll().reroll(context(), [D, E, F, G, H, J])

    assert list(again.current_round) == outfits(G, H, J)
    assert list(again.undo_reroll().current_round) == outfits(A, B, C)
    assert again.undo_reroll().offered == frozenset(outfits(A, B, C, D, E, F, G, H, J))


def test_undoing_a_reroll_is_refused_once_something_is_worn() -> None:
    day = DailySuggestion.start(context(), [A, B, C]).reroll(context(), [D, E, F]).choose(0)

    with pytest.raises(AlreadyWorn):
        day.undo_reroll()


def test_undoing_a_reroll_needs_one() -> None:
    day = DailySuggestion.start(context(), [A, B, C])

    with pytest.raises(NothingToUndo):
        day.undo_reroll()
