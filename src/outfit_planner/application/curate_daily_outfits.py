"""Use case: get the day's three outfit suggestions."""

from __future__ import annotations

import logging
from dataclasses import dataclass
from datetime import date

from outfit_planner.application.errors import RankerContractViolated
from outfit_planner.application.ports import (
    AppointmentSource,
    Clock,
    ImageGenerationFailed,
    OutfitHistoryRepository,
    OutfitImageGenerator,
    OutfitRanker,
    SuggestionRepository,
    WardrobeRepository,
    WeatherProvider,
)
from outfit_planner.domain.curation.context import CurationContext
from outfit_planner.domain.curation.curator import DEFAULT_SHORTLIST_SIZE, build_shortlist
from outfit_planner.domain.curation.scoring import DEFAULT_WEIGHTS, ScoredOutfit, ScoringWeights
from outfit_planner.domain.curation.selection import select_diverse
from outfit_planner.domain.suggestions import SUGGESTIONS_PER_DAY, DailySuggestions, Suggestion

logger = logging.getLogger(__name__)


@dataclass
class CurateDailyOutfits:
    """Curate, render and remember the suggestions for a day; reuse them if they exist."""

    wardrobe: WardrobeRepository
    history: OutfitHistoryRepository
    suggestions: SuggestionRepository
    weather: WeatherProvider
    appointments: AppointmentSource
    ranker: OutfitRanker
    images: OutfitImageGenerator
    clock: Clock
    shortlist_size: int = DEFAULT_SHORTLIST_SIZE
    weights: ScoringWeights = DEFAULT_WEIGHTS

    def execute(self, day: date | None = None) -> DailySuggestions:
        day = day or self.clock.today()
        existing = self.suggestions.get(day)
        if existing is not None:
            return existing

        context = CurationContext(
            day=day,
            weather=self.weather.forecast_for(day),
            appointments=tuple(self.appointments.appointments_on(day)),
            history=tuple(self.history.list_chosen(before=day)),
        )
        shortlist = build_shortlist(
            self.wardrobe.list_items(), context, self.shortlist_size, self.weights
        )
        ranked = self._rank(shortlist, context)
        picked = select_diverse(ranked, SUGGESTIONS_PER_DAY)

        daily = DailySuggestions(
            day=day,
            suggestions=tuple(self._suggestion(scored, context) for scored in picked),
        )
        self.suggestions.save(daily)
        return daily

    def _rank(self, shortlist: list[ScoredOutfit], context: CurationContext) -> list[ScoredOutfit]:
        ranked = list(self.ranker.rank(shortlist, context))
        allowed = {s.outfit.key for s in shortlist}
        strangers = [s.outfit.key for s in ranked if s.outfit.key not in allowed]
        if strangers:
            raise RankerContractViolated(
                f"ranker returned outfits not on the shortlist: {strangers}"
            )
        # A ranker may drop candidates; keep them as a fallback after its picks.
        seen = {s.outfit.key for s in ranked}
        return ranked + [s for s in shortlist if s.outfit.key not in seen]

    def _suggestion(self, scored: ScoredOutfit, context: CurationContext) -> Suggestion:
        try:
            image = self.images.generate(scored.outfit, context)
        except ImageGenerationFailed:
            logger.warning("could not render outfit %s", scored.outfit.key, exc_info=True)
            image = None
        return Suggestion(
            outfit=scored.outfit,
            score=scored.score,
            breakdown=dict(scored.breakdown),
            compromises=scored.violations,
            image=image,
        )
