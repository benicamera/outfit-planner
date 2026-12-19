from datetime import date

import pytest

from outfit_planner.domain.errors import InvalidItem
from outfit_planner.domain.wardrobe import Category, PhotoRef, WashCycle
from tests.builders import details, item


@pytest.mark.parametrize("warmth", [0, 6])
def test_warmth_outside_one_to_five_is_rejected(warmth: int) -> None:
    with pytest.raises(InvalidItem):
        details(warmth=warmth)


def test_an_item_must_suit_some_dress_code() -> None:
    with pytest.raises(InvalidItem):
        details(codes=())


def test_revising_bumps_the_revision_and_keeps_the_photo_unless_replaced() -> None:
    tee = item("tee", Category.TOP)

    revised = tee.revise(details("tee", warmth=2))
    rephotographed = revised.revise(revised.details, PhotoRef("new"))

    assert (revised.revision, revised.photo, revised.details.warmth) == (2, tee.photo, 2)
    assert (rephotographed.revision, rephotographed.photo) == (3, PhotoRef("new"))


def test_revising_with_nothing_changed_keeps_the_revision() -> None:
    tee = item("tee", Category.TOP)

    assert tee.revise(tee.details) == tee
    assert tee.revise(tee.details, tee.photo) == tee


def test_retiring_keeps_the_item() -> None:
    retired = item("tee", Category.TOP).retire()

    assert retired.retired
    assert retired.id == "tee"


def test_unretiring_brings_the_item_back_as_it_was() -> None:
    tee = item("tee", Category.TOP)

    assert tee.retire().unretire() == tee


@pytest.mark.parametrize(("wears", "days"), [(0, 2), (1, -1)])
def test_a_wash_cycle_needs_a_wear_and_no_negative_days(wears: int, days: int) -> None:
    with pytest.raises(InvalidItem):
        WashCycle(wears, days)


def on(day: int) -> date:
    return date(2026, 12, day)


SHIRT = item("shirt", Category.TOP, wash=WashCycle(wears=2, days=3))


@pytest.mark.parametrize(
    ("worn_on", "day", "in_laundry"),
    [
        ([], on(10), False),
        ([on(1)], on(2), False),
        ([on(1), on(2)], on(3), True),
        ([on(1), on(2)], on(5), True),
        ([on(1), on(2)], on(6), False),
        ([on(1), on(2), on(3)], on(5), True),
        ([on(1), on(2), on(3), on(4)], on(7), True),
        ([on(1), on(2), on(3), on(4)], on(8), False),
        ([on(1), on(2)], on(2), False),
    ],
)
def test_every_second_wear_sends_the_shirt_to_the_wash_for_three_days(
    worn_on: list[date], day: date, in_laundry: bool
) -> None:
    assert SHIRT.in_laundry(worn_on, day) == in_laundry


def test_an_item_without_a_wash_cycle_is_never_in_the_wash() -> None:
    shoes = item("shoes", Category.SHOES)

    assert not shoes.in_laundry([on(day) for day in range(1, 20)], on(20))


@pytest.mark.parametrize(
    ("worn_on", "washed_on", "day", "in_laundry"),
    [
        ([], on(10), on(10), True),
        ([], on(10), on(12), True),
        ([], on(10), on(13), False),
        ([on(8), on(9)], on(9), on(13), False),
        ([on(9), on(14)], on(10), on(15), False),
        ([on(14), on(15)], on(10), on(16), True),
        ([on(1), on(2)], on(10), on(4), True),
    ],
)
def test_a_hand_wash_takes_three_days_from_that_day_and_restarts_the_count(
    worn_on: list[date], washed_on: date, day: date, in_laundry: bool
) -> None:
    assert SHIRT.wash(washed_on).in_laundry(worn_on, day) == in_laundry


def test_washing_keeps_the_revision() -> None:
    assert SHIRT.wash(on(10)).revision == SHIRT.revision


def test_an_item_without_a_wash_cycle_cannot_be_washed() -> None:
    with pytest.raises(InvalidItem):
        item("shoes", Category.SHOES).wash(on(10))


def test_recording_an_older_wash_keeps_the_later_one() -> None:
    washed = SHIRT.wash(on(24)).wash(on(10))

    assert washed.in_laundry([], on(24))
