"""Soft scoring: how good an outfit is for the day, on a 0..1 scale."""

from __future__ import annotations

from collections.abc import Mapping
from dataclasses import dataclass, field

from outfit_planner.domain.curation.context import CurationContext
from outfit_planner.domain.curation.rules import violations
from outfit_planner.domain.curation.taste import TasteProfile
from outfit_planner.domain.outfit import Outfit
from outfit_planner.domain.wardrobe import Formality

_WARMTH_FIT_RANGE = 5.0
_RAIN_WITHOUT_WATERPROOF_SHOES = 0.8
_FORMALITY_SPAN = Formality.FORMAL - Formality.CASUAL
_COLOR_HARMONY_BY_ACCENTS = {0: 1.0, 1: 1.0, 2: 0.75, 3: 0.4}
_COLOR_HARMONY_BUSY = 0.1


@dataclass(frozen=True)
class ScoringWeights:
    """Relative weights of the fit criteria, and how hard staleness pulls a score down.

    Staleness multiplies rather than adds: taste rewards exactly the outfits that were
    worn recently, so an additive penalty would be cancelled out by it.
    """

    weather: float = 0.35
    occasion: float = 0.25
    color: float = 0.15
    taste: float = 0.25
    staleness_penalty: float = 0.5
    """Share of the score lost by an outfit worn yesterday (0 = ignore repeats)."""

    def criteria(self) -> dict[str, float]:
        return {
            "weather": self.weather,
            "occasion": self.occasion,
            "color": self.color,
            "taste": self.taste,
        }


DEFAULT_WEIGHTS = ScoringWeights()


@dataclass(frozen=True)
class ScoredOutfit:
    outfit: Outfit
    score: float
    breakdown: Mapping[str, float] = field(default_factory=dict)
    violations: tuple[str, ...] = ()

    @property
    def is_acceptable(self) -> bool:
        return not self.violations


def score_outfit(
    outfit: Outfit,
    context: CurationContext,
    taste: TasteProfile,
    weights: ScoringWeights = DEFAULT_WEIGHTS,
) -> ScoredOutfit:
    breakdown = {
        "weather": weather_fit(outfit, context),
        "occasion": occasion_fit(outfit, context),
        "color": color_harmony(outfit),
        "taste": taste.affinity(outfit),
        "variety": 1.0 - taste.staleness(outfit),
    }
    weight_by_name = weights.criteria()
    total_weight = sum(weight_by_name.values())
    fit = sum(breakdown[name] * w for name, w in weight_by_name.items()) / total_weight
    score = fit * (1.0 - weights.staleness_penalty * (1.0 - breakdown["variety"]))
    return ScoredOutfit(outfit, score, breakdown, violations(outfit, context))


def weather_fit(outfit: Outfit, context: CurationContext) -> float:
    """1 at the target warmth, falling to 0 five steps away; wet feet in rain cost 20 %."""
    fit = max(0.0, 1.0 - abs(outfit.warmth - context.target_warmth) / _WARMTH_FIT_RANGE)
    if context.weather.is_rainy and not outfit.shoes.waterproof:
        fit *= _RAIN_WITHOUT_WATERPROOF_SHOES
    return fit


def occasion_fit(outfit: Outfit, context: CurationContext) -> float:
    """0 if underdressed; otherwise 1, minus a penalty for overdressing."""
    required = context.required_formality
    if outfit.formality < required:
        return 0.0
    overdressed = max(0.0, outfit.mean_formality - required)
    return 1.0 - overdressed / _FORMALITY_SPAN


def color_harmony(outfit: Outfit) -> float:
    """Neutrals go with everything; each extra accent colour makes the outfit busier."""
    accents = sum(1 for color in outfit.colors if not color.is_neutral)
    return _COLOR_HARMONY_BY_ACCENTS.get(accents, _COLOR_HARMONY_BUSY)
