from datetime import timedelta

import pytest

from outfit_planner.application.ports import Image
from outfit_planner.application.wardrobe import AddItem, RetireItem, ReviseItem, WashItem
from outfit_planner.domain.errors import InvalidItem, ItemNotFound
from outfit_planner.domain.wardrobe import Category, ItemId, WashCycle
from tests.builders import DAY, details
from tests.fakes import InMemoryPhotoStore, InMemoryWardrobe

PHOTO = Image(b"front.jpg", "image/jpeg")


def test_adding_stores_the_photo_and_the_item() -> None:
    items, photos = InMemoryWardrobe(), InMemoryPhotoStore()

    added = AddItem(items, photos)(details("tee", Category.TOP), PHOTO)

    assert items.active_items() == [added]
    assert photos.get(added.photo) == PHOTO


def test_revising_without_a_photo_keeps_it_and_with_one_replaces_it() -> None:
    items, photos = InMemoryWardrobe(), InMemoryPhotoStore()
    added = AddItem(items, photos)(details("tee", Category.TOP), PHOTO)
    revise = ReviseItem(items, photos)

    warmer = revise(added.id, details("tee", Category.TOP, warmth=4))
    rephotographed = revise(added.id, warmer.details, Image(b"back.jpg", "image/jpeg"))

    assert (warmer.revision, warmer.photo, warmer.details.warmth) == (2, added.photo, 4)
    assert rephotographed.revision == 3
    assert photos.get(rephotographed.photo) == Image(b"back.jpg", "image/jpeg")
    assert items.get_many([added.id]) == [rephotographed]


def test_retiring_hides_the_item_from_curation_but_keeps_it() -> None:
    items, photos = InMemoryWardrobe(), InMemoryPhotoStore()
    added = AddItem(items, photos)(details("tee", Category.TOP), PHOTO)

    RetireItem(items)(added.id)

    assert items.active_items() == []
    assert items.get_many([added.id])[0].retired


def test_retiring_an_unknown_item_is_rejected() -> None:
    with pytest.raises(ItemNotFound):
        RetireItem(InMemoryWardrobe())(ItemId("ghost"))


def test_washing_takes_the_item_out_of_suggestions_and_saves_it() -> None:
    items, photos = InMemoryWardrobe(), InMemoryPhotoStore()
    shirt = details("shirt", Category.TOP, wash=WashCycle(wears=3, days=2))
    added = AddItem(items, photos)(shirt, PHOTO)

    washed = WashItem(items)(added.id, DAY)

    assert items.get_many([added.id]) == [washed]
    assert washed.in_laundry([], DAY)
    assert not washed.in_laundry([], DAY + timedelta(days=2))


def test_washing_an_item_without_a_wash_cycle_is_rejected() -> None:
    items, photos = InMemoryWardrobe(), InMemoryPhotoStore()
    added = AddItem(items, photos)(details("boots", Category.SHOES), PHOTO)

    with pytest.raises(InvalidItem):
        WashItem(items)(added.id, DAY)
