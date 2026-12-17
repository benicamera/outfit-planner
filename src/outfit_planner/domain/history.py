"""The outfits the user chose on past days."""

from __future__ import annotations

from dataclasses import dataclass
from datetime import date

from outfit_planner.domain.wardrobe import ItemId


@dataclass(frozen=True)
class ChosenOutfit:
    """The outfit picked on a day, stored by item ids so it survives wardrobe edits."""

    day: date
    item_ids: frozenset[ItemId]
