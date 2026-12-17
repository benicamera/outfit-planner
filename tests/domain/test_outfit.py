import pytest

from outfit_planner.domain.errors import InvalidClothingItem, InvalidOutfit
from outfit_planner.domain.outfit import Outfit
from outfit_planner.domain.wardrobe import Color, Formality
from tests.factories import bottom, one_piece, outer, shoes, top


def test_item_warmth_must_be_on_the_scale():
    with pytest.raises(InvalidClothingItem):
        top("t", warmth=6)


def test_top_bottom_and_shoes_make_an_outfit():
    outfit = Outfit.of(top("t"), bottom("b"), shoes("s"))
    assert outfit.shoes.id == "s"
    assert outfit.outerwear is None


def test_one_piece_and_shoes_make_an_outfit():
    assert Outfit.of(one_piece("d"), shoes("s")).garments[0].id == "d"


@pytest.mark.parametrize(
    "items",
    [
        (top("t"), bottom("b")),
        (top("t"), shoes("s")),
        (top("t"), bottom("b"), shoes("s"), shoes("s2")),
        (one_piece("d"), top("t"), shoes("s")),
        (top("t"), bottom("b"), shoes("s"), outer("o1"), outer("o2")),
    ],
)
def test_invalid_compositions_are_rejected(items):
    with pytest.raises(InvalidOutfit):
        Outfit.of(*items)


def test_key_ignores_item_order():
    a = Outfit.of(top("t"), bottom("b"), shoes("s"))
    b = Outfit.of(shoes("s"), bottom("b"), top("t"))
    assert a.key == b.key


def test_warmth_is_mean_garment_warmth_plus_outer_layer():
    outfit = Outfit.of(top("t", warmth=1), bottom("b", warmth=3), shoes("s"), outer("o", warmth=4))
    assert outfit.warmth == 6


def test_formality_is_the_weakest_indoor_item_and_ignores_the_coat():
    outfit = Outfit.of(
        top("t", formality=Formality.BUSINESS),
        bottom("b", formality=Formality.BUSINESS),
        shoes("s", formality=Formality.SMART_CASUAL),
        outer("o", formality=Formality.CASUAL),
    )
    assert outfit.formality is Formality.SMART_CASUAL


def test_colors_union_of_items():
    outfit = Outfit.of(
        top("t", colors=(Color.RED,)), bottom("b", colors=(Color.DENIM,)), shoes("s")
    )
    assert outfit.colors == {Color.RED, Color.DENIM, Color.BLACK}
