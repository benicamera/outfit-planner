from dataclasses import replace

import pytest

from outfit_planner.domain.errors import UnknownItem
from outfit_planner.domain.wardrobe import Category, ItemId
from tests.application.conftest import World, photo_of
from tests.builders import details
from tests.fakes import PhotoStoreDown

COAT = details("Wool coat", Category.OUTERWEAR, warmth=5)


def test_an_added_item_is_active_with_its_photo() -> None:
    world = World()

    added = world.add_item(COAT, photo_of("coat"))

    assert world.wardrobe.list_active() == [added]
    assert added.details == COAT
    assert added.revision == 1
    assert world.photos.get(added.photo) == photo_of("coat")


def test_each_added_item_gets_its_own_id() -> None:
    world = World()

    first = world.add_item(COAT, photo_of("coat"))
    second = world.add_item(COAT, photo_of("coat"))

    assert first.id != second.id
    assert len(world.wardrobe.list_active()) == 2


def test_no_item_is_saved_when_its_photo_cannot_be_stored() -> None:
    world = World()
    world.photos.available = False

    with pytest.raises(PhotoStoreDown):
        world.add_item(COAT, photo_of("coat"))
    assert world.wardrobe.list_active() == []


def test_revising_replaces_the_details_as_a_new_revision() -> None:
    world = World()
    added = world.add_item(COAT, photo_of("coat"))

    revised = world.revise_item(added.id, replace(COAT, warmth=4))

    assert world.wardrobe.list_active() == [revised]
    assert (revised.id, revised.revision, revised.warmth) == (added.id, 2, 4)
    assert revised.photo == added.photo


def test_revising_with_a_photo_stores_and_uses_it() -> None:
    world = World()
    added = world.add_item(COAT, photo_of("coat"))
    better = photo_of("the same coat, in daylight")

    revised = world.revise_item(added.id, COAT, better)

    assert world.photos.get(revised.photo) == better
    assert revised.revision == 2


def test_retiring_removes_the_item_from_the_active_wardrobe_but_keeps_it() -> None:
    world = World()
    added = world.add_item(COAT, photo_of("coat"))

    retired = world.retire_item(added.id)

    assert world.wardrobe.list_active() == []
    assert world.wardrobe.get_many([added.id]) == {added.id: retired}
    assert retired.retired


def test_revising_an_unknown_item_is_refused() -> None:
    with pytest.raises(UnknownItem):
        World().revise_item(ItemId("no-such-item"), COAT)


def test_retiring_an_unknown_item_is_refused() -> None:
    with pytest.raises(UnknownItem):
        World().retire_item(ItemId("no-such-item"))
