"""Picking the final outfits from a ranked list."""

from __future__ import annotations

from collections.abc import Sequence

from outfit_planner.domain.curation.scoring import ScoredOutfit

DEFAULT_MAX_SHARED_ITEMS = 1


def select_diverse(
    ranked: Sequence[ScoredOutfit],
    count: int,
    max_shared_items: int = DEFAULT_MAX_SHARED_ITEMS,
) -> list[ScoredOutfit]:
    """Pick ``count`` outfits in rank order so that any two share at most ``max_shared_items``.

    Rule-abiding outfits always come before ones that break a rule, whatever the ranker
    said. When the limit leaves too few outfits it is relaxed one item at a time, but
    a rule-breaking outfit is only considered once every rule-abiding one has been.
    """
    acceptable = [s for s in ranked if s.is_acceptable]
    compromised = [s for s in ranked if not s.is_acceptable]
    largest = max((len(s.outfit.items) for s in ranked), default=0)

    picked: list[ScoredOutfit] = []
    for group in (acceptable, compromised):
        for limit in range(max_shared_items, largest + 1):
            for candidate in group:
                if len(picked) == count:
                    return picked
                ids = candidate.outfit.item_ids
                if candidate not in picked and all(
                    len(ids & p.outfit.item_ids) <= limit for p in picked
                ):
                    picked.append(candidate)
    return picked
