from datetime import timedelta

import pytest

from outfit_planner.domain.context import Appointment, CurationContext
from outfit_planner.domain.curation import RuleBasedCurator
from outfit_planner.domain.outfit import Outfit
from outfit_planner.domain.wardrobe import Category, ClothingItem, DressCode
from tests.builders import TODAY, appointment, basic_wardrobe, context, item, outfit, past_day
from tests.builders import weather as weather_on

FORMAL = DressCode.FORMAL
BUSINESS = DressCode.BUSINESS
CASUAL = DressCode.CASUAL
SPORT = DressCode.SPORT


def ranked(ctx: CurationContext) -> list[Outfit]:
    return list(RuleBasedCurator().candidates(ctx))


def ids(o: Outfit) -> set[str]:
    return set(o.item_ids)


def test_every_wearable_combination_is_offered_without_weather_or_appointments() -> None:
    wardrobe = [
        item("tee", Category.TOP),
        item("shirt", Category.TOP),
        item("jeans", Category.BOTTOM),
        item("dress", Category.ONE_PIECE),
        item("sneakers", Category.SHOES),
        item("boots", Category.SHOES),
        item("coat", Category.OUTERWEAR),
        item("watch", Category.ACCESSORY),
    ]

    candidates = ranked(context(wardrobe))

    # (tee or shirt with jeans, or the dress) x shoes x (coat or not) x (watch or not)
    assert len(set(candidates)) == len(candidates) == 3 * 2 * 2 * 2
    by_id = {i.id: i for i in wardrobe}
    for candidate in candidates:
        assert Outfit.compose(by_id[i] for i in candidate.item_ids) == candidate


RAIN_WARDROBE = [
    item("tee", Category.TOP, warmth=2),
    item("chinos", Category.BOTTOM, warmth=2),
    item("sneakers", Category.SHOES, warmth=2),
    item("wellies", Category.SHOES, warmth=2, waterproof=True),
    item("rain-jacket", Category.OUTERWEAR, warmth=2, waterproof=True),
]


def test_rain_ranks_waterproof_items_and_outerwear_first() -> None:
    candidates = ranked(context(RAIN_WARDROBE, weather=weather_on(18, 24, rain_pct=80)))

    assert candidates[0] == outfit("tee", "chinos", "wellies", "rain-jacket")


def test_a_warm_dry_day_ranks_an_outfit_without_outerwear_first() -> None:
    candidates = ranked(context(RAIN_WARDROBE, weather=weather_on(18, 24, rain_pct=10)))

    assert "rain-jacket" not in ids(candidates[0])


# Names sort so that ranking by name alone would pick the in-between items.
TEMPERATURE_WARDROBE = [
    item("tee", Category.TOP, warmth=1),
    item("cotton-shirt", Category.TOP, warmth=2),
    item("wool-sweater", Category.TOP, warmth=4),
    item("shorts", Category.BOTTOM, warmth=1),
    item("chinos", Category.BOTTOM, warmth=2),
    item("wool-trousers", Category.BOTTOM, warmth=4),
    item("sandals", Category.SHOES, warmth=1),
    item("canvas-shoes", Category.SHOES, warmth=2),
    item("winter-boots", Category.SHOES, warmth=4),
    item("winter-coat", Category.OUTERWEAR, warmth=5),
]


def test_a_cold_day_ranks_warm_items_and_a_coat_first() -> None:
    candidates = ranked(context(TEMPERATURE_WARDROBE, weather=weather_on(-4, 2)))

    assert candidates[0] == outfit("wool-sweater", "wool-trousers", "winter-boots", "winter-coat")


def test_a_hot_day_ranks_light_items_without_a_coat_first() -> None:
    candidates = ranked(context(TEMPERATURE_WARDROBE, weather=weather_on(24, 32)))

    assert candidates[0] == outfit("tee", "shorts", "sandals")


OCCASION_WARDROBE = [
    item("shirt", Category.TOP, dress_codes=[FORMAL, BUSINESS]),
    item("dress-shirt", Category.TOP, dress_codes=[FORMAL]),
    item("tee", Category.TOP, dress_codes=[CASUAL]),
    item("suit-trousers", Category.BOTTOM, dress_codes=[FORMAL]),
    item("jeans", Category.BOTTOM, dress_codes=[CASUAL]),
    item("oxfords", Category.SHOES, dress_codes=[FORMAL]),
    item("loafers", Category.SHOES, dress_codes=[FORMAL, BUSINESS]),
    item("sneakers", Category.SHOES, dress_codes=[CASUAL, SPORT]),
]
ALL_FORMAL = {
    outfit(top, "suit-trousers", shoes)
    for top in ("shirt", "dress-shirt")
    for shoes in ("oxfords", "loafers")
}


@pytest.mark.parametrize(
    "event",
    [appointment("Dinner", dress_code=FORMAL), appointment("Anna's wedding")],
    ids=["stated", "inferred-from-title"],
)
def test_a_formal_appointment_ranks_only_formal_outfits_first(event: Appointment) -> None:
    candidates = ranked(context(OCCASION_WARDROBE, appointments=[event]))

    assert set(candidates[: len(ALL_FORMAL)]) == ALL_FORMAL


def test_the_strictest_appointment_of_the_day_decides() -> None:
    wardrobe = [
        item("shirt", Category.TOP, dress_codes=[BUSINESS]),
        item("trousers", Category.BOTTOM, dress_codes=[BUSINESS]),
        item("loafers", Category.SHOES, dress_codes=[BUSINESS]),
        item("track-top", Category.TOP, dress_codes=[SPORT]),
        item("joggers", Category.BOTTOM, dress_codes=[SPORT]),
        item("trainers", Category.SHOES, dress_codes=[SPORT]),
    ]
    day = [appointment("Gym"), appointment("Client pitch")]

    assert ranked(context(wardrobe, appointments=day))[0] == outfit("shirt", "trousers", "loafers")


def test_an_appointment_with_no_known_keyword_changes_nothing() -> None:
    with_call = context(OCCASION_WARDROBE, appointments=[appointment("Call with Sam")])

    assert ranked(with_call) == ranked(context(OCCASION_WARDROBE))


def test_yesterdays_outfit_is_never_suggested() -> None:
    worn = outfit("tee", "jeans", "sneakers")
    yesterday = past_day(TODAY - timedelta(days=1), offered=[worn], worn=worn)

    assert worn not in ranked(context(basic_wardrobe(), history=[yesterday]))


def test_an_outfit_worn_two_days_ago_can_be_suggested() -> None:
    worn = outfit("tee", "jeans", "sneakers")
    earlier = past_day(TODAY - timedelta(days=2), offered=[worn], worn=worn)

    assert worn in ranked(context(basic_wardrobe(), history=[earlier]))


TWIN_TOPS = [
    item("red-tee", Category.TOP),
    item("blue-tee", Category.TOP),
    item("jeans", Category.BOTTOM),
    item("sneakers", Category.SHOES),
]
RED = outfit("red-tee", "jeans", "sneakers")
BLUE = outfit("blue-tee", "jeans", "sneakers")


def order(candidates: list[Outfit]) -> tuple[Outfit, Outfit]:
    return (RED, BLUE) if candidates.index(RED) < candidates.index(BLUE) else (BLUE, RED)


@pytest.mark.parametrize(("rejected", "other"), [(RED, BLUE), (BLUE, RED)])
def test_a_recently_rejected_outfit_ranks_below_an_equal_one(
    rejected: Outfit, other: Outfit
) -> None:
    offered = past_day(TODAY - timedelta(days=5), offered=[rejected])

    assert order(ranked(context(TWIN_TOPS, history=[offered]))) == (other, rejected)


@pytest.mark.parametrize(("worn", "other"), [(RED, BLUE), (BLUE, RED)])
def test_an_outfit_like_one_worn_before_ranks_above_an_equal_one(
    worn: Outfit, other: Outfit
) -> None:
    before = past_day(TODAY - timedelta(days=10), offered=[worn], worn=worn)

    assert order(ranked(context(TWIN_TOPS, history=[before]))) == (worn, other)


@pytest.mark.parametrize(("worn", "other"), [(RED, BLUE), (BLUE, RED)])
def test_items_worn_in_the_last_few_days_rank_below_fresh_ones(worn: Outfit, other: Outfit) -> None:
    lately = past_day(TODAY - timedelta(days=2), offered=[worn], worn=worn)

    assert order(ranked(context(TWIN_TOPS, history=[lately]))) == (other, worn)


def test_the_best_outfits_differ_in_more_than_an_accessory() -> None:
    wardrobe: list[ClothingItem] = [
        *(item(top, Category.TOP) for top in ("tee", "shirt", "sweater")),
        item("jeans", Category.BOTTOM),
        item("sneakers", Category.SHOES),
        *(item(extra, Category.ACCESSORY) for extra in ("watch", "wool-scarf", "yellow-cap")),
    ]

    first_three = ranked(context(wardrobe))[:3]

    tops = {i for o in first_three for i in o.item_ids if i in ("tee", "shirt", "sweater")}
    assert tops == {"tee", "shirt", "sweater"}
