"""Rule-based curation enumerates every wearable combination and ranks it.

The combinations leave accessories out. Accessories are optional, and no rule below
scores them, so adding them would only multiply the search by their number.
"""

from __future__ import annotations

import itertools
import re
from collections import Counter
from collections.abc import Iterator, Mapping, Sequence
from dataclasses import dataclass, field
from functools import cached_property

from outfit_planner.domain.context import Appointment, CurationContext, DailyWeather
from outfit_planner.domain.errors import InvalidSettings
from outfit_planner.domain.outfit import Outfit
from outfit_planner.domain.suggestion import DailySuggestion
from outfit_planner.domain.wardrobe import Category, ClothingItem, DressCode, ItemId

DEFAULT_DRESS_CODE_KEYWORDS: Mapping[DressCode, tuple[str, ...]] = {
    DressCode.FORMAL: ("wedding", "gala", "funeral", "opera", "black tie", "ball"),
    DressCode.BUSINESS: ("interview", "client", "board", "presentation", "conference", "court"),
    DressCode.SMART_CASUAL: ("dinner", "date", "theatre", "theater", "party", "meeting"),
    DressCode.SPORT: ("gym", "run", "yoga", "training", "football", "tennis", "swim", "hike"),
}


@dataclass(frozen=True)
class CurationSettings:
    """The tuning of the rule-based curator. The defaults are a starting point."""

    warmest_outfit_temp_c: float = 24.0
    degrees_per_warmth_step: float = 3.5
    rain_probability: int = 50
    weather_weight: float = 1.0
    rain_penalty: float = 2.0
    dress_code_penalty: float = 3.0
    taste_weight: float = 2.0
    rejected_outfit_penalty: float = 3.0
    recently_worn_item_penalty: float = 1.5
    variety_days: int = 3
    taste_days: int = 28
    dress_code_keywords: Mapping[DressCode, tuple[str, ...]] = field(
        default_factory=lambda: dict(DEFAULT_DRESS_CODE_KEYWORDS)
    )

    def __post_init__(self) -> None:
        if self.degrees_per_warmth_step <= 0:
            raise InvalidSettings("degrees_per_warmth_step must be above 0")
        if not 0 <= self.rain_probability <= 100:
            raise InvalidSettings("rain_probability is a percentage")
        if self.variety_days < 0 or self.taste_days < 0:
            raise InvalidSettings("variety_days and taste_days cannot be negative")

    @cached_property
    def keyword_patterns(self) -> dict[DressCode, re.Pattern[str]]:
        """One pattern per dress code that matches any of its keywords as whole words."""
        return {
            code: re.compile(r"\b(" + "|".join(map(re.escape, words)) + r")\b", re.IGNORECASE)
            for code, words in self.dress_code_keywords.items()
            if words
        }


DEFAULT_SETTINGS = CurationSettings()


def infer_dress_code(
    appointment: Appointment, settings: CurationSettings = DEFAULT_SETTINGS
) -> DressCode:
    if appointment.dress_code is not None:
        return appointment.dress_code
    for code, pattern in settings.keyword_patterns.items():
        if pattern.search(appointment.title):
            return code
    return DressCode.CASUAL


def required_dress_code(
    appointments: Sequence[Appointment] | None, settings: CurationSettings = DEFAULT_SETTINGS
) -> DressCode | None:
    if not appointments:
        return None
    return max(infer_dress_code(appointment, settings) for appointment in appointments)


def outfit_warmth(items: Sequence[ClothingItem]) -> float:
    """Mean warmth of the base layer plus the outerwear's warmth, from 1 to 10."""
    base = [i.details.warmth for i in items if i.category in _BASE_CATEGORIES]
    outer = sum(i.details.warmth for i in items if i.category is Category.OUTERWEAR)
    return sum(base) / len(base) + outer


def target_warmth(weather: DailyWeather, settings: CurationSettings = DEFAULT_SETTINGS) -> float:
    steps = (
        settings.warmest_outfit_temp_c - weather.mean_temp_c
    ) / settings.degrees_per_warmth_step
    return min(10.0, max(1.0, 1.0 + steps))


_BASE_CATEGORIES = frozenset({Category.TOP, Category.BOTTOM, Category.ONE_PIECE})


@dataclass(frozen=True)
class _DaySignals:
    """What the rules need from a context, computed once per day."""

    settings: CurationSettings
    weather: DailyWeather | None
    dress_code: DressCode | None
    item_taste: dict[ItemId, float]
    combination_taste: dict[Outfit, float]
    rejected: frozenset[Outfit]
    recently_worn: frozenset[ItemId]

    @classmethod
    def of(cls, ctx: CurationContext, settings: CurationSettings) -> _DaySignals:
        def days_ago(day: DailySuggestion) -> int:
            return (ctx.day - day.day).days

        past = [day for day in ctx.history if 0 < days_ago(day) <= settings.taste_days]
        worn_days = [day for day in past if day.worn is not None]
        rejected = [outfit for day in past for outfit in day.rejected]
        recent = [day for day in worn_days if days_ago(day) <= settings.variety_days]
        return cls(
            settings=settings,
            weather=ctx.weather,
            dress_code=required_dress_code(ctx.appointments, settings),
            item_taste=_item_taste(worn_days, rejected),
            combination_taste=_combination_taste(ctx, worn_days),
            rejected=frozenset(rejected),
            recently_worn=frozenset(i for day in recent if day.worn for i in day.worn.item_ids),
        )


def _item_taste(worn_days: list[DailySuggestion], rejected: list[Outfit]) -> dict[ItemId, float]:
    """Share of worn days an item was worn, minus share of rejected outfits it was in."""
    worn = Counter(i for day in worn_days if day.worn for i in day.worn.item_ids)
    turned_down = Counter(i for outfit in rejected for i in outfit.item_ids)
    taste: dict[ItemId, float] = {}
    for item_id in worn.keys() | turned_down.keys():
        liked = worn[item_id] / len(worn_days) if worn_days else 0.0
        disliked = turned_down[item_id] / len(rejected) if rejected else 0.0
        taste[item_id] = liked - disliked
    return taste


def _combination_taste(
    ctx: CurationContext, worn_days: list[DailySuggestion]
) -> dict[Outfit, float]:
    """Share of worn days each combination was worn."""
    worn = Counter(ctx.combination(day.worn) for day in worn_days if day.worn)
    return {outfit: count / len(worn_days) for outfit, count in worn.items()}


def _weather_fit(items: Sequence[ClothingItem], outfit: Outfit, day: _DaySignals) -> float:
    if day.weather is None:
        return 0.0
    settings = day.settings
    miss = abs(outfit_warmth(items) - target_warmth(day.weather, settings))
    score = -settings.weather_weight * miss
    rainy = day.weather.precipitation_probability >= settings.rain_probability
    if rainy and not any(item.details.waterproof for item in items):
        score -= settings.rain_penalty
    return score


def _occasion_fit(items: Sequence[ClothingItem], outfit: Outfit, day: _DaySignals) -> float:
    if day.dress_code is None:
        return 0.0
    unsuitable = sum(day.dress_code not in item.details.dress_codes for item in items)
    return -day.settings.dress_code_penalty * unsuitable


def _taste(items: Sequence[ClothingItem], outfit: Outfit, day: _DaySignals) -> float:
    affinity = sum(day.item_taste.get(item.id, 0.0) for item in items) / len(items)
    affinity += day.combination_taste.get(outfit, 0.0)
    penalty = day.settings.rejected_outfit_penalty if outfit in day.rejected else 0.0
    return day.settings.taste_weight * affinity - penalty


def _variety(items: Sequence[ClothingItem], outfit: Outfit, day: _DaySignals) -> float:
    repeated = sum(item.id in day.recently_worn for item in items)
    return -day.settings.recently_worn_item_penalty * repeated


SCORE_TERMS = (_weather_fit, _occasion_fit, _taste, _variety)


@dataclass(frozen=True)
class RuleBasedCurator:
    """Satisfies the `OutfitCurator` port. The same context always gives the same ranking."""

    settings: CurationSettings = DEFAULT_SETTINGS

    def candidates(self, ctx: CurationContext) -> Iterator[tuple[ItemId, ...]]:
        day = _DaySignals.of(ctx, self.settings)
        ranked: list[tuple[float, Outfit]] = []
        for items in _combinations(ctx.available):
            outfit = Outfit.compose(items)
            ranked.append((sum(term(items, outfit, day) for term in SCORE_TERMS), outfit))
        ranked.sort(key=lambda scored: (-scored[0], scored[1].item_ids))
        return (outfit.item_ids for _, outfit in ranked)


def _combinations(available: Sequence[ClothingItem]) -> Iterator[tuple[ClothingItem, ...]]:
    by_category: dict[Category, list[ClothingItem]] = {category: [] for category in Category}
    for item in available:
        by_category[item.category].append(item)
    bases: list[tuple[ClothingItem, ...]] = [
        *itertools.product(by_category[Category.TOP], by_category[Category.BOTTOM]),
        *((one_piece,) for one_piece in by_category[Category.ONE_PIECE]),
    ]
    outers: list[tuple[ClothingItem, ...]] = [(), *((o,) for o in by_category[Category.OUTERWEAR])]
    for base, shoes, outer in itertools.product(bases, by_category[Category.SHOES], outers):
        yield (*base, shoes, *outer)
