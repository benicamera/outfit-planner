import pytest

from outfit_planner.domain.errors import InvalidOutfit
from outfit_planner.domain.outfit import Outfit, outfit_key
from outfit_planner.domain.wardrobe import Category, ClothingItem, DressCode, PhotoRef
from tests.builders import details, ids, item

TEE = item("tee", Category.TOP)
SHIRT = item("shirt", Category.TOP)
JEANS = item("jeans", Category.BOTTOM)
DRESS = item("dress", Category.ONE_PIECE)
SNEAKERS = item("sneakers", Category.SHOES)
BOOTS = item("boots", Category.SHOES)
COAT = item("coat", Category.OUTERWEAR)
PARKA = item("parka", Category.OUTERWEAR)
SCARF = item("scarf", Category.ACCESSORY)
HAT = item("hat", Category.ACCESSORY)


@pytest.mark.parametrize(
    "items",
    [
        [TEE, JEANS, SNEAKERS],
        [DRESS, BOOTS],
        [TEE, JEANS, SNEAKERS, COAT, SCARF, HAT],
    ],
)
def test_wearable_outfits_compose(items: list[ClothingItem]) -> None:
    assert Outfit.compose(items).item_ids == ids(*(i.id for i in items))


@pytest.mark.parametrize(
    "items",
    [
        [TEE, SNEAKERS],
        [JEANS, SNEAKERS],
        [TEE, SHIRT, JEANS, SNEAKERS],
        [TEE, JEANS, DRESS, SNEAKERS],
        [TEE, JEANS],
        [TEE, JEANS, SNEAKERS, BOOTS],
        [TEE, JEANS, SNEAKERS, COAT, PARKA],
        [TEE, JEANS, SNEAKERS, SNEAKERS],
    ],
)
def test_unwearable_outfits_are_rejected(items: list[ClothingItem]) -> None:
    with pytest.raises(InvalidOutfit):
        Outfit.compose(items)


def test_outfits_are_equal_by_content() -> None:
    assert Outfit.compose([TEE, JEANS, SNEAKERS]) == Outfit.compose([SNEAKERS, TEE, JEANS])


def test_key_ignores_order_but_changes_when_an_item_is_revised() -> None:
    key = outfit_key([TEE, JEANS, SNEAKERS])

    assert outfit_key([SNEAKERS, JEANS, TEE]) == key
    assert outfit_key([TEE.revise(details("tee", warmth=2)), JEANS, SNEAKERS]) != key
    assert outfit_key([SHIRT, JEANS, SNEAKERS]) != key


def test_key_changes_with_the_occasion_and_the_person() -> None:
    key = outfit_key([TEE, JEANS, SNEAKERS])
    office = outfit_key([TEE, JEANS, SNEAKERS], DressCode.BUSINESS)
    me = outfit_key([TEE, JEANS, SNEAKERS], person=PhotoRef("me"))

    assert len({key, office, me}) == 3
    assert outfit_key([TEE, JEANS, SNEAKERS], DressCode.BUSINESS) == office
    assert outfit_key([TEE, JEANS, SNEAKERS], DressCode.FORMAL) != office
    assert outfit_key([TEE, JEANS, SNEAKERS], person=PhotoRef("you")) != me
