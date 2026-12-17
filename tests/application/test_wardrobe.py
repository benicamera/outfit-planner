import pytest

from outfit_planner.application.ports import Image
from outfit_planner.application.wardrobe import AddItem, RetireItem, ReviseItem
from outfit_planner.domain.errors import ItemNotFound
from outfit_planner.domain.wardrobe import Category, ItemId
from tests.builders import details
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
