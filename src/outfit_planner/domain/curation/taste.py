"""Learning from the outfits the user chose: long-term taste and short-term variety."""

from __future__ import annotations

from collections import defaultdict
from collections.abc import Iterable, Mapping
from dataclasses import dataclass
from datetime import date
from itertools import combinations

from outfit_planner.domain.history import ChosenOutfit
from outfit_planner.domain.outfit import Outfit
from outfit_planner.domain.wardrobe import ItemId

TASTE_HALF_LIFE_DAYS = 30.0
"""A choice counts half as much for taste after this many days."""
ITEM_REPEAT_WINDOW_DAYS = 7
"""A garment worn within this many days makes an outfit less fresh."""
OUTFIT_REPEAT_WINDOW_DAYS = 14
"""The exact same outfit worn within this many days makes it less fresh."""

type _Pair = tuple[ItemId, ItemId]


@dataclass(frozen=True)
class TasteProfile:
    """Recency-weighted preferences for single items and for pairs of items worn together."""

    today: date
    item_weights: dict[ItemId, float]
    pair_weights: dict[_Pair, float]
    last_worn: dict[ItemId, date]
    last_outfit_worn: dict[frozenset[ItemId], date]

    @classmethod
    def learn(cls, history: Iterable[ChosenOutfit], today: date) -> TasteProfile:
        items: dict[ItemId, float] = defaultdict(float)
        pairs: dict[_Pair, float] = defaultdict(float)
        last_worn: dict[ItemId, date] = {}
        last_outfit: dict[frozenset[ItemId], date] = {}
        for chosen in history:
            if chosen.day >= today:
                continue
            weight = 0.5 ** ((today - chosen.day).days / TASTE_HALF_LIFE_DAYS)
            for item_id in chosen.item_ids:
                items[item_id] += weight
                last_worn[item_id] = max(chosen.day, last_worn.get(item_id, chosen.day))
            for pair in combinations(sorted(chosen.item_ids), 2):
                pairs[pair] += weight
            previous = last_outfit.get(chosen.item_ids, chosen.day)
            last_outfit[chosen.item_ids] = max(chosen.day, previous)
        return cls(today, dict(items), dict(pairs), last_worn, last_outfit)

    def affinity(self, outfit: Outfit) -> float:
        """0..1: how much the outfit resembles past choices. 0 without history."""
        ids = sorted(item.id for item in outfit.items)
        item_score = _normalised_mean(
            (self.item_weights.get(i, 0.0) for i in ids), self.item_weights
        )
        pair_score = _normalised_mean(
            (self.pair_weights.get(pair, 0.0) for pair in combinations(ids, 2)), self.pair_weights
        )
        return (item_score + pair_score) / 2

    def staleness(self, outfit: Outfit) -> float:
        """0..1: how recently the outfit or its garments were worn. 0 means fresh.

        Only garments count: wearing the same shoes or coat every day is normal.
        """
        garment_scores = [
            _recency(self.today, self.last_worn.get(item.id), ITEM_REPEAT_WINDOW_DAYS)
            for item in outfit.garments
        ]
        garments = sum(garment_scores) / len(garment_scores)
        whole = _recency(
            self.today, self.last_outfit_worn.get(outfit.item_ids), OUTFIT_REPEAT_WINDOW_DAYS
        )
        return max(garments, whole)


def _normalised_mean(values: Iterable[float], weights: Mapping[object, float]) -> float:
    """Mean of ``values``, scaled so the strongest weight in the profile counts as 1."""
    collected = list(values)
    if not collected or not weights:
        return 0.0
    return sum(collected) / len(collected) / max(weights.values())


def _recency(today: date, worn: date | None, window_days: int) -> float:
    """1 if worn yesterday, falling linearly to 0 once ``window_days`` have passed."""
    if worn is None:
        return 0.0
    days_ago = (today - worn).days
    if days_ago < 1:
        return 1.0
    return max(0.0, 1.0 - (days_ago - 1) / window_days)
