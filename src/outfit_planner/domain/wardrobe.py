from __future__ import annotations

import dataclasses
from collections.abc import Iterable
from dataclasses import dataclass
from datetime import date, timedelta
from enum import Enum, IntEnum
from typing import NewType

from outfit_planner.domain.errors import InvalidItem

ItemId = NewType("ItemId", str)
PhotoRef = NewType("PhotoRef", str)

MIN_WARMTH = 1
MAX_WARMTH = 5


class Category(Enum):
    TOP = "top"
    BOTTOM = "bottom"
    ONE_PIECE = "one-piece"
    OUTERWEAR = "outerwear"
    SHOES = "shoes"
    ACCESSORY = "accessory"


class DressCode(IntEnum):
    """Ordered from least to most strict, so the strictest of a day is the max."""

    SPORT = 0
    CASUAL = 1
    SMART_CASUAL = 2
    BUSINESS = 3
    FORMAL = 4


@dataclass(frozen=True)
class WashCycle:
    """After `wears` wears the item goes to the wash and is unavailable for `days` days."""

    wears: int
    days: int

    def __post_init__(self) -> None:
        if self.wears < 1:
            raise InvalidItem("an item is worn at least once before washing")
        if self.days < 0:
            raise InvalidItem("washing cannot take a negative number of days")


@dataclass(frozen=True)
class ItemDetails:
    """The part of an item the user edits."""

    name: str
    category: Category
    warmth: int
    dress_codes: frozenset[DressCode]
    colors: tuple[str, ...] = ()
    description: str = ""
    waterproof: bool = False
    wash: WashCycle | None = None

    def __post_init__(self) -> None:
        if not self.name.strip():
            raise InvalidItem("an item needs a name")
        if not MIN_WARMTH <= self.warmth <= MAX_WARMTH:
            raise InvalidItem(f"warmth must be {MIN_WARMTH} to {MAX_WARMTH}, got {self.warmth}")
        if not self.dress_codes:
            raise InvalidItem("an item must suit at least one dress code")


@dataclass(frozen=True)
class ClothingItem:
    id: ItemId
    details: ItemDetails
    photo: PhotoRef
    revision: int = 1
    retired: bool = False
    washed_on: date | None = None

    @property
    def category(self) -> Category:
        return self.details.category

    def revise(self, details: ItemDetails, photo: PhotoRef | None = None) -> ClothingItem:
        """A new revision, unless nothing changes: the revision is part of the key of every
        image the item is in, so a new one draws those images again."""
        photo = self.photo if photo is None else photo
        if (details, photo) == (self.details, self.photo):
            return self
        return dataclasses.replace(self, details=details, photo=photo, revision=self.revision + 1)

    def retire(self) -> ClothingItem:
        return dataclasses.replace(self, retired=True)

    def unretire(self) -> ClothingItem:
        return dataclasses.replace(self, retired=False)

    def wash(self, day: date) -> ClothingItem:
        """Washes the item by hand on `day`. The revision stays, so its images stay valid.

        Only the latest hand wash is kept, so recording an older one changes nothing.
        """
        if self.details.wash is None:
            raise InvalidItem(f"{self.details.name} has no wash cycle")
        if self.washed_on is not None and self.washed_on >= day:
            return self
        return dataclasses.replace(self, washed_on=day)

    def in_laundry(self, worn_on: Iterable[date], day: date) -> bool:
        """Whether the item is in the wash on `day`, given the days it was worn.

        Every `wash.wears`-th wear sends it to the wash for the `wash.days` days after that
        wear. A wear while it is in the wash counts toward the next cycle. A hand wash on a
        day puts it in the wash for `wash.days` days from that day, and the count of wears
        starts again after it.
        """
        cycle = self.details.wash
        if cycle is None:
            return False
        washed_on = self.washed_on if self.washed_on and self.washed_on <= day else None
        wears = 0
        back_after: date | None = None
        if washed_on is not None:
            back_after = washed_on + timedelta(days=cycle.days - 1)
        counted = (d for d in worn_on if d < day and (washed_on is None or d > washed_on))
        for worn in sorted(counted):
            wears += 1
            if wears == cycle.wears:
                wears = 0
                back_after = worn + timedelta(days=cycle.days)
        return back_after is not None and day <= back_after
