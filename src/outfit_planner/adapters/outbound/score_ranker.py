"""The default ranker: trusts the domain score. An LLM ranker can replace it later."""

from __future__ import annotations

from collections.abc import Sequence

from outfit_planner.domain.curation.context import CurationContext
from outfit_planner.domain.curation.scoring import ScoredOutfit


class ScoreRanker:
    def rank(
        self, candidates: Sequence[ScoredOutfit], context: CurationContext
    ) -> Sequence[ScoredOutfit]:
        return sorted(candidates, key=lambda s: (len(s.violations), -s.score, s.outfit.key))
