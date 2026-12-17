import pytest

from outfit_planner.domain.errors import InvalidItem
from outfit_planner.domain.wardrobe import Category, PhotoRef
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


def test_retiring_keeps_the_item() -> None:
    retired = item("tee", Category.TOP).retire()

    assert retired.retired
    assert retired.id == "tee"
