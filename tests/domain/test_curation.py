import dataclasses
import random
import time
from collections import Counter
from datetime import timedelta

import pytest

from outfit_planner.domain.context import CurationContext
from outfit_planner.domain.curation import (
    CurationSettings,
    RuleBasedCurator,
    Taste,
    infer_dress_code,
    required_dress_code,
)
from outfit_planner.domain.errors import InvalidSettings, NotEnoughOutfits
from outfit_planner.domain.outfit import Outfit
from outfit_planner.domain.suggestion import DailySuggestion
from outfit_planner.domain.wardrobe import Category, ClothingItem, DressCode, ItemId, WashCycle
from tests.builders import DAY, appointment, context, ids, item, wardrobe, weather

A = ids("tee", "jeans", "sneakers")
B = ids("sweater", "jeans", "boots")
C = ids("dress", "sneakers")


def ranked(ctx: CurationContext) -> list[tuple[ItemId, ...]]:
    return list(RuleBasedCurator().candidates(ctx))


def first_three(ctx: CurationContext) -> list[tuple[ItemId, ...]]:
    return ranked(ctx)[:3]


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


def test_cold_day_proposes_only_outfits_with_the_coat() -> None:
    assert all("coat" in outfit for outfit in ranked(context(weather=weather(-10, -4))))


def test_hot_day_proposes_no_coat() -> None:
    candidates = ranked(context(weather=weather(24, 30)))

    assert ids("tee", "shorts", "sneakers") in candidates
    assert not any("coat" in outfit for outfit in candidates)


def test_rainy_day_proposes_only_outfits_with_something_waterproof() -> None:
    candidates = ranked(context(weather=weather(14, 20, rain=80)))

    assert all("boots" in outfit or "coat" in outfit for outfit in candidates)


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

    candidates = ranked(context(items, appointments=day))

    assert ids("shirt", "trousers", "loafers") in candidates[:3]
    assert ids("tee", "jeans", "sneakers") not in candidates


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


def test_an_item_earns_a_point_per_wear_and_pairs_worn_together_a_factor() -> None:
    history = [worn_day(1, A, [A, B, C]), worn_day(2, A, [A, B, C]), worn_day(3, B, [A, B, C])]

    taste = Taste.learn(history, CurationSettings())

    assert taste.score(Outfit(A)) == pytest.approx((2 + 3 + 2) * 1.3**2)
    assert taste.score(Outfit(B)) == pytest.approx((1 + 3 + 1) * 0.1**2)
    tee_jeans_boots = ids("tee", "jeans", "boots")
    tee, jeans, boots = 2 * 1.3 * 1.0, 3 * 1.3 * 0.1, 1 * 1.0 * 0.1
    assert taste.score(Outfit(tee_jeans_boots)) == pytest.approx(tee + jeans + boots)
    assert taste.score(Outfit(C)) == 2


def test_with_outerwear_each_item_is_scaled_by_its_three_pairs() -> None:
    with_coat = ids("tee", "jeans", "sneakers", "coat")
    history = [worn_day(1, with_coat, [A, B, C]), worn_day(2, A, [A, B, C])]

    taste = Taste.learn(history, CurationSettings())

    coat_pairs, base_pairs = 0.1, 1.3
    base_item = 2 * base_pairs * base_pairs * coat_pairs
    coat = 1 * coat_pairs**3
    assert taste.score(Outfit(with_coat)) == pytest.approx(3 * base_item + coat)


def test_pair_factors_fall_linearly_by_rank_between_the_settings() -> None:
    shorts = ids("tee", "shorts", "sneakers")
    history = [worn_day(n, outfit, [A, B, C]) for n, outfit in enumerate([A, A, A, B, B, shorts])]
    settings = CurationSettings(most_chosen_factor=2.0, least_chosen_factor=0.5)

    factors = Taste.learn(history, settings).pair_factors

    assert factors[frozenset(ids("tee", "sneakers"))] == 2.0
    assert factors[frozenset(ids("tee", "jeans"))] == pytest.approx(1.5)
    assert factors[frozenset(ids("jeans", "boots"))] == pytest.approx(1.0)
    assert factors[frozenset(ids("tee", "shorts"))] == 0.5


def test_no_history_still_offers_three_outfits_that_change_from_day_to_day() -> None:
    rounds = {tuple(first_three(context(day=DAY + timedelta(days=n)))) for n in range(20)}

    assert all(len(set(round_)) == 3 for round_ in rounds)
    assert len(rounds) > 1


def test_outfits_worn_more_are_offered_more_often() -> None:
    history = [worn_day(n, A, [A, B, C]) for n in range(1, 6)] + [worn_day(6, B, [A, B, C])]

    offered = Counter(
        outfit
        for n in range(300)
        for outfit in first_three(context(history=history, day=DAY + timedelta(days=n)))
    )

    assert offered[A] > offered[B] > 0


def test_the_third_outfit_comes_from_the_other_half_when_the_first_two_share_one() -> None:
    history = [worn_day(n, outfit, [A, B, C]) for n, outfit in enumerate([A, A, B, C], 1)]
    taste = Taste.learn(history, CurationSettings())
    ranking = sorted(ranked(context()), key=lambda o: (-taste.score(Outfit(o)), o))
    upper = set(ranking[: (len(ranking) + 1) // 2])
    cases: Counter[str] = Counter()

    for n in range(300):
        first, second, third = first_three(context(history=history, day=DAY + timedelta(days=n)))
        if first in upper and second in upper:
            cases["both upper"] += 1
            assert third not in upper
        elif first not in upper and second not in upper:
            cases["both lower"] += 1
            assert third in upper

    assert cases["both upper"] and cases["both lower"]


def test_outfits_offered_earlier_that_day_are_not_proposed() -> None:
    earlier = frozenset({Outfit(A), Outfit(B), Outfit(C)})
    ctx = CurationContext(DAY, tuple(wardrobe()), None, None, (), offered=earlier)

    candidates = ranked(ctx)

    assert len(candidates) == 17
    assert not {A, B, C} & set(candidates)


def test_dress_code_keywords_are_settings() -> None:
    german = CurationSettings(dress_code_keywords={DressCode.BUSINESS: ("kundentermin",)})

    assert infer_dress_code(appointment("Kundentermin Müller"), german) == DressCode.BUSINESS
    assert infer_dress_code(appointment("Client pitch"), german) == DressCode.CASUAL


@pytest.mark.parametrize(
    "bad",
    [
        {"degrees_per_warmth_step": 0},
        {"rain_probability": 101},
        {"fit_tolerance": -1},
        {"least_chosen_factor": -0.1},
        {"least_chosen_factor": 1.5, "most_chosen_factor": 1.0},
    ],
)
def test_nonsense_settings_are_rejected(bad: dict[str, float]) -> None:
    with pytest.raises(InvalidSettings):
        CurationSettings(**bad)  # pyright: ignore[reportArgumentType]


def test_items_in_the_wash_are_not_proposed() -> None:
    jeans = item("jeans", Category.BOTTOM, wash=WashCycle(wears=1, days=2))
    items = [i for i in wardrobe() if i.id != "jeans"] + [jeans]

    candidates = ranked(context(items, history=[worn_day(2, A, [A, B, C])]))

    assert candidates
    assert not any("jeans" in candidate for candidate in candidates)


def test_same_context_gives_the_same_candidates() -> None:
    ctx = context(weather=weather(3, 9, rain=60), history=[worn_day(3, A, [A, B, C])])

    assert ranked(ctx) == ranked(ctx)


def many(category: Category, count: int, warmth: int = 3) -> list[ClothingItem]:
    return [item(f"{category.value}-{n:02}", category, warmth) for n in range(count)]


def test_a_large_wardrobe_keeps_the_outfit_worn_most() -> None:
    items = [*many(Category.TOP, 30), *many(Category.BOTTOM, 20), *many(Category.SHOES, 10)]
    favourite = ids("top-29", "bottom-19", "shoes-09")
    others = [ids(f"top-{n:02}", f"bottom-{n:02}", f"shoes-{n:02}") for n in range(9)]
    history = [worn_day(n, favourite, [A, B, C]) for n in range(1, 6)] + [
        worn_day(n, outfit, [A, B, C]) for n, outfit in enumerate(others, 6)
    ]

    assert favourite in ranked(context(items, history=history))


def test_a_large_wardrobe_keeps_the_best_outfit_when_it_needs_an_item_never_worn() -> None:
    items = [*many(Category.TOP, 12), *many(Category.BOTTOM, 2), *many(Category.SHOES, 2)]
    worn = [ids(f"top-{n:02}", "bottom-00", "shoes-00") for n in range(11)]
    history = [worn_day(n, outfit, [A, B, C]) for n, outfit in enumerate(worn, 1)]
    taste = Taste.learn(history, CurationSettings())

    for n in range(10):
        candidates = ranked(context(items, history=history, day=DAY + timedelta(days=n)))
        best = max(candidates, key=lambda outfit: taste.score(Outfit(outfit)))
        assert best == ids("top-11", "bottom-00", "shoes-00")


def test_a_large_wardrobe_still_offers_an_item_never_worn() -> None:
    items = [*many(Category.TOP, 6), *many(Category.BOTTOM, 2), *many(Category.SHOES, 2)]
    worn = [ids(f"top-{n:02}", "bottom-00", "shoes-00") for n in range(5)]
    history = [worn_day(n, outfit, [A, B, C]) for n, outfit in enumerate(worn * 2, 1)]

    offered = {
        item_id
        for n in range(30)
        for outfit in first_three(context(items, history=history, day=DAY + timedelta(days=n)))
        for item_id in outfit
    }

    assert "top-05" in offered


def test_a_large_wardrobe_keeps_the_only_coat_warm_enough_for_a_cold_day() -> None:
    jackets = many(Category.OUTERWEAR, 8, warmth=1)
    coat = item("coat", Category.OUTERWEAR, warmth=5)
    items = [*many(Category.TOP, 2), *many(Category.BOTTOM, 2), *many(Category.SHOES, 2)]
    worn = [ids("top-00", "bottom-00", "shoes-00", jacket.id) for jacket in jackets]
    history = [worn_day(n, outfit, [A, B, C]) for n, outfit in enumerate(worn, 1)]

    candidates = ranked(context([*items, *jackets, coat], weather(-10, -4), history=history))

    assert candidates
    assert all("coat" in outfit for outfit in candidates)


def rounds_until_none_is_new(items: list[ClothingItem]) -> list[list[tuple[ItemId, ...]]]:
    """Each round of the day, from the first until a re-roll finds nothing new."""
    curator = RuleBasedCurator()
    ctx = context(items)
    day = DailySuggestion.start(ctx, curator.candidates(ctx))
    while True:
        ctx = dataclasses.replace(context(items), offered=day.offered)
        try:
            day = day.reroll(ctx, curator.candidates(ctx))
        except NotEnoughOutfits:
            return [[outfit.item_ids for outfit in round_] for round_ in day.rounds]


def test_a_wardrobe_of_one_outfit_offers_it() -> None:
    items = [
        item("tee", Category.TOP),
        item("jeans", Category.BOTTOM),
        item("sneakers", Category.SHOES),
    ]

    assert rounds_until_none_is_new(items) == [[A]]


def test_re_rolls_offer_every_outfit_of_a_small_wardrobe_once() -> None:
    items = [
        *many(Category.TOP, 5),
        item("jeans", Category.BOTTOM),
        item("sneakers", Category.SHOES),
    ]

    rounds = rounds_until_none_is_new(items)

    assert [len(round_) for round_ in rounds] == [3, 2]
    assert sorted(outfit for round_ in rounds for outfit in round_) == [
        ids(f"top-{n:02}", "jeans", "sneakers") for n in range(5)
    ]


def test_re_rolls_offer_three_while_a_large_group_still_has_three_new_outfits() -> None:
    items = [
        *many(Category.TOP, 9),
        item("jeans", Category.BOTTOM),
        item("sneakers", Category.SHOES),
    ]

    rounds = rounds_until_none_is_new(items)

    assert [len(round_) for round_ in rounds] == [3, 3, 3]
    assert len({outfit for round_ in rounds for outfit in round_}) == 9


def test_a_wardrobe_of_250_items_is_curated_within_a_second() -> None:
    draw = random.Random(1)
    sizes = {
        Category.TOP: 70,
        Category.BOTTOM: 40,
        Category.ONE_PIECE: 25,
        Category.SHOES: 30,
        Category.OUTERWEAR: 25,
        Category.ACCESSORY: 60,
    }
    items = [
        item(f"{category.value}-{n:02}", category, warmth=draw.randint(1, 5))
        for category, count in sizes.items()
        for n in range(count)
    ]
    worn = [Category.TOP, Category.BOTTOM, Category.SHOES, Category.OUTERWEAR]
    history = [
        worn_day(n, ids(*(f"{c.value}-{draw.randrange(sizes[c]):02}" for c in worn)), [A, B, C])
        for n in range(1, 101)
    ]
    ctx = context(items, weather(12, 18), history=history)

    start = time.perf_counter()
    candidates = first_three(ctx)

    assert time.perf_counter() - start < 1
    assert len(set(candidates)) == 3
