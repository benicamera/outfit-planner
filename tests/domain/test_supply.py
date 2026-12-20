import dataclasses
from datetime import timedelta

from outfit_planner.domain.outfit import Outfit
from outfit_planner.domain.suggestion import DailySuggestion
from outfit_planner.domain.supply import WEARABLE, Supply, ToAdd
from outfit_planner.domain.wardrobe import Category, WashCycle
from tests.builders import DAY, context, ids, item, wardrobe

TEE = item("tee", Category.TOP)
JEANS = item("jeans", Category.BOTTOM)
SNEAKERS = item("sneakers", Category.SHOES)


def test_a_full_wardrobe_makes_every_combination_and_needs_nothing() -> None:
    supply = Supply.of(context([*wardrobe(), item("scarf", Category.ACCESSORY)]))

    assert supply == Supply(outfits=20, new=20, in_wash=0, to_add=None)


def test_one_outfit_needs_two_more_clothes_of_any_kind_for_three() -> None:
    supply = Supply.of(context([TEE, JEANS, SNEAKERS]))

    assert (supply.outfits, supply.to_add) == (1, ToAdd(2, WEARABLE))


def test_no_outfit_names_what_makes_a_first_one() -> None:
    supply = Supply.of(context([TEE, SNEAKERS, item("scarf", Category.ACCESSORY)]))

    assert supply == Supply(0, 0, 0, ToAdd(1, (Category.BOTTOM, Category.ONE_PIECE)))


def test_no_single_kind_of_clothes_makes_an_outfit_of_tops_alone() -> None:
    supply = Supply.of(context([TEE, item("sweater", Category.TOP)]))

    assert (supply.outfits, supply.to_add) == (0, None)


def test_clothes_in_the_wash_make_no_outfit_that_day() -> None:
    once = WashCycle(wears=1, days=2)
    items = [
        item("tee", Category.TOP, wash=once),
        item("sweater", Category.TOP),
        item("jeans", Category.BOTTOM, wash=once),
        item("shorts", Category.BOTTOM),
        SNEAKERS,
        item("coat", Category.OUTERWEAR),
    ]
    worn = Outfit(ids("tee", "jeans", "sneakers"))
    yesterday = DailySuggestion(DAY - timedelta(days=1), ((worn,),), None, None, worn)

    supply = Supply.of(context(items, history=[yesterday]))

    assert supply == Supply(outfits=2, new=2, in_wash=2, to_add=ToAdd(1, WEARABLE))


def test_outfits_offered_that_day_are_no_longer_new() -> None:
    retired_since = Outfit(ids("old tee", "jeans", "sneakers"))
    offered = frozenset({Outfit(ids("tee", "jeans", "sneakers")), retired_since})

    supply = Supply.of(dataclasses.replace(context(), offered=offered))

    assert (supply.outfits, supply.new) == (20, 19)
