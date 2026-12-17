from dataclasses import replace

import pytest

from outfit_planner.domain.errors import InvalidItem
from outfit_planner.domain.wardrobe import Category, ClothingItem, ItemId, PhotoRef
from tests.builders import details, item


@pytest.mark.parametrize("warmth", [0, 6])
def test_details_refuse_warmth_outside_one_to_five(warmth: int) -> None:
    with pytest.raises(InvalidItem):
        details(warmth=warmth)


@pytest.mark.parametrize("warmth", [0, 6])
def test_item_refuses_warmth_outside_one_to_five(warmth: int) -> None:
    with pytest.raises(InvalidItem):
        item("tee", Category.TOP, warmth=warmth)


@pytest.mark.parametrize("warmth", [1, 5])
def test_warmth_one_to_five_is_accepted(warmth: int) -> None:
    assert item("tee", Category.TOP, warmth=warmth).warmth == warmth


def test_a_new_item_is_active_at_its_first_revision() -> None:
    new = ClothingItem.create(ItemId("tee"), details("Tee"), PhotoRef("abc"))

    assert (new.id, new.revision, new.retired, new.photo) == ("tee", 1, False, "abc")
    assert new.details == details("Tee")


def test_revising_replaces_the_details_and_bumps_the_revision() -> None:
    original = ClothingItem.create(ItemId("tee"), details("Tee", warmth=2), PhotoRef("abc"))

    revised = original.revise(replace(original.details, warmth=3))

    assert revised.id == original.id
    assert revised.revision == 2
    assert revised.warmth == 3
    assert revised.photo == "abc"


def test_revising_with_a_photo_replaces_it() -> None:
    original = ClothingItem.create(ItemId("tee"), details("Tee"), PhotoRef("abc"))

    revised = original.revise(original.details, PhotoRef("def"))

    assert (revised.photo, revised.revision) == ("def", 2)


def test_retiring_keeps_the_revision() -> None:
    original = item("tee", Category.TOP, revision=4)

    retired = original.retire()

    assert retired.retired
    assert retired.revision == 4
