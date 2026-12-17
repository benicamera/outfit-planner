"""Building the shortlist of candidates that a ranker reorders."""

from __future__ import annotations

from collections import Counter
from collections.abc import Iterable

from outfit_planner.domain.curation.context import CurationContext
from outfit_planner.domain.curation.generation import generate_outfits
from outfit_planner.domain.curation.scoring import (
    DEFAULT_WEIGHTS,
    ScoredOutfit,
    ScoringWeights,
    score_outfit,
)
from outfit_planner.domain.curation.taste import TasteProfile
from outfit_planner.domain.errors import IncompleteWardrobe
from outfit_planner.domain.wardrobe import ClothingItem, ItemId

DEFAULT_SHORTLIST_SIZE = 20
MAX_SHORTLIST_APPEARANCES_PER_GARMENT = 3
"""Keeps one favourite top from filling the whole shortlist."""


def build_shortlist(
    items: Iterable[ClothingItem],
    context: CurationContext,
    size: int = DEFAULT_SHORTLIST_SIZE,
    weights: ScoringWeights = DEFAULT_WEIGHTS,
) -> list[ScoredOutfit]:
    """Score every outfit the wardrobe allows and keep the best, most varied ``size``.

    Rule-abiding outfits come first, then by score. Raises ``IncompleteWardrobe`` if the
    wardrobe cannot make a single outfit.
    """
    taste = TasteProfile.learn(context.history, context.day)
    scored = [score_outfit(o, context, taste, weights) for o in generate_outfits(items)]
    if not scored:
        raise IncompleteWardrobe(
            "the wardrobe needs shoes and either a top and a bottom or a one-piece"
        )
    scored.sort(key=lambda s: (len(s.violations), -s.score, s.outfit.key))

    shortlist: list[ScoredOutfit] = []
    leftovers: list[ScoredOutfit] = []
    appearances: Counter[ItemId] = Counter()
    for candidate in scored:
        if len(shortlist) == size:
            break
        garments = [item.id for item in candidate.outfit.garments]
        if all(appearances[g] < MAX_SHORTLIST_APPEARANCES_PER_GARMENT for g in garments):
            shortlist.append(candidate)
            appearances.update(garments)
        elif len(leftovers) < size:
            leftovers.append(candidate)
    # A small wardrobe may not have enough variety: top up with the best of the rest.
    shortlist.extend(leftovers[: size - len(shortlist)])
    shortlist.sort(key=lambda s: (len(s.violations), -s.score, s.outfit.key))
    return shortlist
