from datetime import timedelta

import pytest

from outfit_planner.domain.context import CurationContext
from outfit_planner.domain.curation import (
    CurationSettings,
    RuleBasedCurator,
    infer_dress_code,
    required_dress_code,
)
from outfit_planner.domain.errors import InvalidSettings
from outfit_planner.domain.outfit import Outfit
from outfit_planner.domain.suggestion import DailySuggestion
from outfit_planner.domain.wardrobe import Category, DressCode, ItemId, WashCycle
from tests.builders import DAY, appointment, context, ids, item, wardrobe, weather

A = ids("tee", "jeans", "sneakers")
B = ids("sweater", "jeans", "boots")
C = ids("dress", "sneakers")


def ranked(ctx: CurationContext) -> list[tuple[ItemId, ...]]:
    return list(RuleBasedCurator().candidates(ctx))


def worn_day(
    days_ago: int, worn: tuple[ItemId, ...], offered: list[tuple[ItemId, ...]]
) -> DailySuggestion:
    round_ = (Outfit(offered[0]), Outfit(offered[1]), Outfit(offered[2]))
    return DailySuggestion(DAY - timedelta(days=days_ago), (round_,), None, None, Outfit(worn))


def test_proposes_every_wearable_combination_without_accessories_once() -> None:
    items = [
        *wardrobe(),
        item("scarf", Category.ACCESSORY),
        item("old", Category.TOP, retired=True),
    ]

    candidates = ranked(context(items))

    assert len(candidates) == len(set(candidates)) == 20
    assert all(Outfit.compose(i for i in items if i.id in c).item_ids == c for c in candidates)
    assert not any("scarf" in c or "old" in c for c in candidates)


def test_cold_day_puts_the_warmest_layers_first() -> None:
    assert ranked(context(weather=weather(-5, 1)))[0] == ids("sweater", "jeans", "boots", "coat")


def test_hot_day_puts_the_lightest_outfit_first_and_no_coat() -> None:
    top_two = ranked(context(weather=weather(24, 30)))[:2]

    assert set(top_two) == {ids("tee", "shorts", "boots"), ids("tee", "shorts", "sneakers")}


def test_rainy_day_prefers_outfits_with_something_waterproof() -> None:
    top_four = ranked(context(weather=weather(14, 20, rain=80)))[:4]

    assert all("boots" in outfit for outfit in top_four)


def test_appointments_require_their_strictest_dress_code() -> None:
    casual = {DressCode.CASUAL}
    business = {DressCode.BUSINESS, DressCode.SMART_CASUAL}
    items = [
        item("tee", Category.TOP, codes=casual),
        item("shirt", Category.TOP, codes=business),
        item("jeans", Category.BOTTOM, codes=casual),
        item("trousers", Category.BOTTOM, codes=business),
        item("sneakers", Category.SHOES, codes=casual),
        item("loafers", Category.SHOES, codes=business),
    ]
    day = [appointment("Coffee"), appointment("Client presentation")]

    assert ranked(context(items, appointments=day))[0] == ids("shirt", "trousers", "loafers")


@pytest.mark.parametrize(
    ("title", "code"),
    [
        ("Client pitch", DressCode.BUSINESS),
        ("Brunch with Sam", DressCode.CASUAL),
        ("Morning run", DressCode.SPORT),
        ("Wedding of Ana", DressCode.FORMAL),
        ("DINNER at Luca's", DressCode.SMART_CASUAL),
        ("Dentist", DressCode.CASUAL),
    ],
)
def test_dress_code_is_inferred_from_the_title(title: str, code: DressCode) -> None:
    assert infer_dress_code(appointment(title)) == code


def test_a_stated_dress_code_beats_the_title() -> None:
    assert infer_dress_code(appointment("Gym", DressCode.FORMAL)) == DressCode.FORMAL


def test_no_appointments_means_no_dress_code() -> None:
    assert required_dress_code([]) is None
    assert required_dress_code([appointment("Yoga"), appointment("Gala")]) == DressCode.FORMAL


def test_yesterdays_outfit_can_be_worn_again_but_ranks_after_fresh_ones() -> None:
    candidates = ranked(context(history=[worn_day(1, A, [A, B, C])]))

    assert A in candidates
    assert candidates.index(A) > candidates.index(ids("dress", "boots"))


def test_settings_are_injected() -> None:
    history = [worn_day(1, A, [A, B, C])]
    loyal = CurationSettings(taste_weight=100.0, recently_worn_item_penalty=0.0)

    assert next(RuleBasedCurator(loyal).candidates(context(history=history))) == A


def test_dress_code_keywords_are_settings() -> None:
    german = CurationSettings(dress_code_keywords={DressCode.BUSINESS: ("kundentermin",)})

    assert infer_dress_code(appointment("Kundentermin Müller"), german) == DressCode.BUSINESS
    assert infer_dress_code(appointment("Client pitch"), german) == DressCode.CASUAL


@pytest.mark.parametrize(
    "bad",
    [{"degrees_per_warmth_step": 0}, {"rain_probability": 101}, {"taste_days": -1}],
)
def test_nonsense_settings_are_rejected(bad: dict[str, float]) -> None:
    with pytest.raises(InvalidSettings):
        CurationSettings(**bad)  # pyright: ignore[reportArgumentType]


def test_items_worn_in_the_last_days_rank_lower() -> None:
    history = [worn_day(2, A, [A, B, C])]

    candidates = ranked(context(history=history))

    assert candidates.index(A) > candidates.index(ids("dress", "boots"))


def test_taste_favours_what_was_worn_and_disfavours_what_was_turned_down() -> None:
    history = [worn_day(10, A, [A, B, C])]

    candidates = ranked(context(history=history))

    assert candidates[0] == A
    assert set(candidates[-2:]) == {B, C}


def test_items_in_the_wash_are_not_proposed() -> None:
    jeans = item("jeans", Category.BOTTOM, wash=WashCycle(wears=1, days=2))
    items = [i for i in wardrobe() if i.id != "jeans"] + [jeans]

    candidates = ranked(context(items, history=[worn_day(2, A, [A, B, C])]))

    assert candidates
    assert not any("jeans" in candidate for candidate in candidates)


def test_taste_looks_back_four_weeks() -> None:
    assert ranked(context(history=[worn_day(29, A, [A, B, C])])) == ranked(context())
    assert ranked(context(history=[worn_day(28, A, [A, B, C])])) != ranked(context())


def test_same_context_gives_the_same_ranking() -> None:
    ctx = context(weather=weather(3, 9, rain=60), history=[worn_day(3, A, [A, B, C])])

    assert ranked(ctx) == ranked(ctx)


def test_combinations_worn_before_rank_above_the_same_items_mixed_otherwise() -> None:
    sweater_shorts_boots = ids("sweater", "shorts", "boots")
    dress_coat = ids("dress", "boots", "coat")
    history = [
        worn_day(10, A, [A, C, dress_coat]),
        worn_day(11, sweater_shorts_boots, [sweater_shorts_boots, C, dress_coat]),
    ]

    assert set(ranked(context(history=history))[:2]) == {A, sweater_shorts_boots}
