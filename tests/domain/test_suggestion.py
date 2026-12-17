from collections.abc import Iterator

import pytest

from outfit_planner.domain.errors import AlreadyWorn, InvalidChoice, NotEnoughOutfits
from outfit_planner.domain.outfit import Outfit
from outfit_planner.domain.suggestion import DailySuggestion
from outfit_planner.domain.wardrobe import Category
from tests.builders import appointment, basic_wardrobe, context, item, outfit, weather

TEE_JEANS = outfit("tee", "jeans", "sneakers")
SHIRT_JEANS = outfit("shirt", "jeans", "sneakers")
SWEATER_JEANS = outfit("sweater", "jeans", "sneakers")
TEE_CHINOS = outfit("tee", "chinos", "boots")
SHIRT_CHINOS = outfit("shirt", "chinos", "boots")
SWEATER_CHINOS = outfit("sweater", "chinos", "boots")
CTX = context(basic_wardrobe())


def started() -> DailySuggestion:
    return DailySuggestion.start(CTX, [TEE_JEANS, SHIRT_JEANS, SWEATER_JEANS])


def test_start_keeps_the_first_three_candidates_in_order() -> None:
    day = DailySuggestion.start(CTX, [SHIRT_JEANS, TEE_JEANS, SWEATER_JEANS, TEE_CHINOS])

    assert day.rounds == ((SHIRT_JEANS, TEE_JEANS, SWEATER_JEANS),)
    assert day.current_round == (SHIRT_JEANS, TEE_JEANS, SWEATER_JEANS)
    assert day.day == CTX.day
    assert day.worn is None


def test_start_records_the_weather_and_appointments_it_was_curated_for() -> None:
    rainy = weather(8, 12, rain_pct=90)
    meeting = appointment("Board meeting")
    ctx = context(basic_wardrobe(), weather=rainy, appointments=[meeting])

    day = DailySuggestion.start(ctx, [TEE_JEANS, SHIRT_JEANS, SWEATER_JEANS])

    assert (day.weather, day.appointments) == (rainy, (meeting,))


def test_start_skips_a_candidate_with_an_item_not_in_the_wardrobe() -> None:
    invented = outfit("tee", "jeans", "loafers")

    day = DailySuggestion.start(CTX, [invented, TEE_JEANS, SHIRT_JEANS, SWEATER_JEANS])

    assert day.current_round == (TEE_JEANS, SHIRT_JEANS, SWEATER_JEANS)


def test_start_skips_a_candidate_with_a_retired_item() -> None:
    ctx = context([*basic_wardrobe(), item("sandals", Category.SHOES, retired=True)])
    with_retired = outfit("tee", "jeans", "sandals")

    day = DailySuggestion.start(ctx, [with_retired, TEE_JEANS, SHIRT_JEANS, SWEATER_JEANS])

    assert with_retired not in day.current_round


def test_start_skips_an_unwearable_candidate() -> None:
    no_shoes = outfit("tee", "jeans")

    day = DailySuggestion.start(CTX, [no_shoes, TEE_JEANS, SHIRT_JEANS, SWEATER_JEANS])

    assert day.current_round == (TEE_JEANS, SHIRT_JEANS, SWEATER_JEANS)


def test_start_skips_a_repeated_candidate() -> None:
    same_as_first = outfit("sneakers", "jeans", "tee")

    day = DailySuggestion.start(CTX, [TEE_JEANS, same_as_first, SHIRT_JEANS, SWEATER_JEANS])

    assert day.current_round == (TEE_JEANS, SHIRT_JEANS, SWEATER_JEANS)


def test_start_fails_without_three_valid_distinct_candidates() -> None:
    with pytest.raises(NotEnoughOutfits):
        DailySuggestion.start(CTX, [TEE_JEANS, SHIRT_JEANS, TEE_JEANS, outfit("tee")])


def test_start_stops_asking_for_candidates_after_three() -> None:
    def endless() -> Iterator[Outfit]:
        yield from (TEE_JEANS, SHIRT_JEANS, SWEATER_JEANS)
        raise AssertionError("asked for a fourth candidate")

    assert len(DailySuggestion.start(CTX, endless()).current_round) == 3


def test_reroll_adds_a_round_of_outfits_not_offered_that_day() -> None:
    day = started().reroll(CTX, [TEE_JEANS, TEE_CHINOS, SHIRT_JEANS, SHIRT_CHINOS, SWEATER_CHINOS])

    assert day.rounds == (
        (TEE_JEANS, SHIRT_JEANS, SWEATER_JEANS),
        (TEE_CHINOS, SHIRT_CHINOS, SWEATER_CHINOS),
    )
    assert day.current_round == (TEE_CHINOS, SHIRT_CHINOS, SWEATER_CHINOS)


def test_reroll_keeps_the_days_weather_and_appointments() -> None:
    rainy = weather(8, 12, rain_pct=90)
    first = DailySuggestion.start(
        context(basic_wardrobe(), weather=rainy, appointments=[]),
        [TEE_JEANS, SHIRT_JEANS, SWEATER_JEANS],
    )

    day = first.reroll(CTX, [TEE_CHINOS, SHIRT_CHINOS, SWEATER_CHINOS])

    assert (day.weather, day.appointments) == (rainy, ())


def test_reroll_fails_without_three_new_outfits() -> None:
    with pytest.raises(NotEnoughOutfits):
        started().reroll(CTX, [TEE_JEANS, SHIRT_JEANS, SWEATER_JEANS, TEE_CHINOS, SHIRT_CHINOS])


@pytest.mark.parametrize(
    "worn",
    [started().choose(0), started().wear(TEE_CHINOS)],
    ids=["after-choosing", "after-recording"],
)
def test_reroll_is_refused_once_something_is_worn(worn: DailySuggestion) -> None:
    with pytest.raises(AlreadyWorn):
        worn.reroll(CTX, [TEE_CHINOS, SHIRT_CHINOS, SWEATER_CHINOS])


def test_choosing_wears_one_of_the_current_three() -> None:
    day = started().choose(1)

    assert day.worn == SHIRT_JEANS
    assert day.chosen_index == 1


def test_a_choice_can_be_changed() -> None:
    day = started().choose(1).choose(2)

    assert day.worn == SWEATER_JEANS
    assert day.chosen_index == 2


def test_choosing_picks_from_the_latest_round() -> None:
    day = started().reroll(CTX, [TEE_CHINOS, SHIRT_CHINOS, SWEATER_CHINOS]).choose(0)

    assert day.worn == TEE_CHINOS


@pytest.mark.parametrize("index", [-1, 3])
def test_choosing_outside_the_current_three_is_refused(index: int) -> None:
    with pytest.raises(InvalidChoice):
        started().choose(index)


def test_wearing_another_outfit_replaces_the_choice() -> None:
    day = started().choose(0).wear(TEE_CHINOS)

    assert day.worn == TEE_CHINOS
    assert day.chosen_index is None


def test_rejected_is_everything_offered_except_what_was_worn() -> None:
    day = started().reroll(CTX, [TEE_CHINOS, SHIRT_CHINOS, SWEATER_CHINOS])

    assert set(day.rejected) == {
        TEE_JEANS,
        SHIRT_JEANS,
        SWEATER_JEANS,
        TEE_CHINOS,
        SHIRT_CHINOS,
        SWEATER_CHINOS,
    }
    assert set(day.choose(1).rejected) == {
        TEE_JEANS,
        SHIRT_JEANS,
        SWEATER_JEANS,
        TEE_CHINOS,
        SWEATER_CHINOS,
    }
