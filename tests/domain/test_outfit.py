import pytest

from outfit_planner.domain.errors import InvalidOutfit
from outfit_planner.domain.outfit import Outfit, outfit_key
from outfit_planner.domain.wardrobe import Category, ClothingItem
from tests.builders import item

TOP = item("tee", Category.TOP)
TOP_2 = item("shirt", Category.TOP)
BOTTOM = item("jeans", Category.BOTTOM)
BOTTOM_2 = item("chinos", Category.BOTTOM)
DRESS = item("dress", Category.ONE_PIECE)
SHOES = item("sneakers", Category.SHOES)
SHOES_2 = item("boots", Category.SHOES)
COAT = item("coat", Category.OUTERWEAR)
JACKET = item("jacket", Category.OUTERWEAR)
SCARF = item("scarf", Category.ACCESSORY)
WATCH = item("watch", Category.ACCESSORY)


@pytest.mark.parametrize(
    "items",
    [
        [TOP, BOTTOM, SHOES],
        [DRESS, SHOES],
        [TOP, BOTTOM, SHOES, COAT],
        [DRESS, SHOES, COAT, SCARF, WATCH],
    ],
    ids=["top-bottom-shoes", "one-piece-shoes", "with-outerwear", "with-accessories"],
)
def test_a_wearable_outfit_is_composed(items: list[ClothingItem]) -> None:
    assert set(Outfit.compose(items).item_ids) == {i.id for i in items}


@pytest.mark.parametrize(
    "items",
    [
        [TOP, SHOES],
        [BOTTOM, SHOES],
        [TOP, TOP_2, BOTTOM, SHOES],
        [TOP, BOTTOM, BOTTOM_2, SHOES],
        [TOP, BOTTOM, DRESS, SHOES],
        [DRESS, DRESS, SHOES],
        [TOP, BOTTOM],
        [TOP, BOTTOM, SHOES, SHOES_2],
        [TOP, BOTTOM, SHOES, COAT, JACKET],
        [TOP, BOTTOM, SHOES, SHOES],
        [TOP, BOTTOM, SHOES, WATCH, WATCH],
        [],
    ],
    ids=[
        "top-without-bottom",
        "bottom-without-top",
        "two-tops",
        "two-bottoms",
        "top-bottom-and-one-piece",
        "same-one-piece-twice",
        "no-shoes",
        "two-pairs-of-shoes",
        "two-outerwear",
        "same-shoes-twice",
        "same-accessory-twice",
        "nothing",
    ],
)
def test_an_unwearable_outfit_is_refused(items: list[ClothingItem]) -> None:
    with pytest.raises(InvalidOutfit):
        Outfit.compose(items)


def test_a_retired_item_is_refused_unless_allowed() -> None:
    items = [TOP, BOTTOM, SHOES.retire()]

    with pytest.raises(InvalidOutfit):
        Outfit.compose(items)
    assert Outfit.compose(items, allow_retired=True) == Outfit.compose([TOP, BOTTOM, SHOES])


def test_outfits_are_equal_by_content_whatever_the_order() -> None:
    assert Outfit.compose([TOP, BOTTOM, SHOES]) == Outfit.compose([SHOES, TOP, BOTTOM])
    assert Outfit((SHOES.id, TOP.id, BOTTOM.id)) == Outfit((TOP.id, BOTTOM.id, SHOES.id))


def test_the_key_depends_on_the_items_not_their_order() -> None:
    assert outfit_key([TOP, BOTTOM, SHOES]) == outfit_key([SHOES, BOTTOM, TOP])
    assert outfit_key([TOP, BOTTOM, SHOES]) != outfit_key([TOP_2, BOTTOM, SHOES])


def test_the_key_changes_when_an_item_is_revised() -> None:
    revised_top = TOP.revise(TOP.details)

    assert outfit_key([revised_top, BOTTOM, SHOES]) != outfit_key([TOP, BOTTOM, SHOES])
