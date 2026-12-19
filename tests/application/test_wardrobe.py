from datetime import date, timedelta

import pytest

from outfit_planner.application.ports import Image
from outfit_planner.application.wardrobe import (
    AddItem,
    GetWardrobeView,
    RetireItem,
    ReviseItem,
    UnretireItem,
    WashItem,
)
from outfit_planner.domain.errors import InvalidItem, ItemNotFound
from outfit_planner.domain.outfit import Outfit
from outfit_planner.domain.suggestion import DailySuggestion
from outfit_planner.domain.wardrobe import Category, ItemId, WashCycle
from tests.builders import DAY, details, ids, item, wardrobe
from tests.fakes import InMemoryPhotoStore, InMemorySuggestions, InMemoryWardrobe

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


def test_unretiring_makes_the_item_active_again() -> None:
    items, photos = InMemoryWardrobe(), InMemoryPhotoStore()
    added = AddItem(items, photos)(details("tee", Category.TOP), PHOTO)
    RetireItem(items)(added.id)

    restored = UnretireItem(items)(added.id)

    assert restored == added
    assert (items.active_items(), items.retired_items()) == ([added], [])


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


def _worn_on(day: date, *item_ids: str) -> DailySuggestion:
    offered = (
        Outfit(ids("tee", "jeans", "sneakers")),
        Outfit(ids("sweater", "jeans", "boots")),
        Outfit(ids("dress", "sneakers")),
    )
    return DailySuggestion(day, (offered,), None, None, Outfit(ids(*item_ids)))


def test_the_wardrobe_view_lists_active_items_in_category_order() -> None:
    items = InMemoryWardrobe([*wardrobe(), item("old", Category.TOP, retired=True)])

    view = GetWardrobeView(items, InMemorySuggestions())(DAY)

    assert [entry.item.details.name for entry in view] == [
        "sweater", "tee", "jeans", "shorts", "dress", "coat", "boots", "sneakers",
    ]  # fmt: skip
    assert [entry.in_wash_until for entry in view] == [None] * 8


def test_an_item_worn_its_cycle_is_in_the_wash_until_its_last_wash_day() -> None:
    shirt = item("shirt", Category.TOP, wash=WashCycle(wears=2, days=2))
    days = InMemorySuggestions()
    for worn in (DAY - timedelta(days=3), DAY - timedelta(days=1)):
        days.save(_worn_on(worn, "shirt", "jeans", "sneakers"))

    view = GetWardrobeView(InMemoryWardrobe([shirt, *wardrobe()]), days)

    assert view(DAY - timedelta(days=1))[0].in_wash_until is None
    assert view(DAY)[0].in_wash_until == DAY + timedelta(days=1)
    assert view(DAY + timedelta(days=2))[0].in_wash_until is None


def test_an_item_worn_again_while_in_the_wash_stays_there_longer() -> None:
    shirt = item("shirt", Category.TOP, wash=WashCycle(wears=1, days=1))
    days = InMemorySuggestions()
    days.save(_worn_on(DAY - timedelta(days=1), "shirt", "jeans", "sneakers"))
    days.save(_worn_on(DAY, "shirt", "jeans", "sneakers"))

    [entry] = GetWardrobeView(InMemoryWardrobe([shirt]), days)(DAY)

    assert entry.in_wash_until == DAY + timedelta(days=1)


def test_a_hand_washed_item_is_in_the_wash_for_its_cycles_days() -> None:
    shirt = item("shirt", Category.TOP, wash=WashCycle(wears=3, days=3)).wash(DAY)

    [entry] = GetWardrobeView(InMemoryWardrobe([shirt]), InMemorySuggestions())(DAY)

    assert entry.in_wash_until == DAY + timedelta(days=2)
