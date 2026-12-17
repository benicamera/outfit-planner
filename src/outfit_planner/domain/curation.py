"""Rule-based curation enumerates every wearable combination and ranks it.

The combinations leave accessories out. Accessories are optional, and no rule below
scores them, so adding them would only multiply the search by their number.
"""

from __future__ import annotations

import itertools
import re
from collections import Counter
from collections.abc import Iterator, Sequence
from dataclasses import dataclass
from datetime import timedelta

from outfit_planner.domain.context import Appointment, CurationContext, DailyWeather
from outfit_planner.domain.outfit import Outfit
from outfit_planner.domain.suggestion import DailySuggestion
from outfit_planner.domain.wardrobe import Category, ClothingItem, DressCode, ItemId

WARMEST_OUTFIT_TEMP_C = 24.0
DEGREES_PER_WARMTH_STEP = 3.5
RAIN_PROBABILITY = 50

WEATHER_WEIGHT = 1.0
RAIN_PENALTY = 2.0
DRESS_CODE_PENALTY = 3.0
TASTE_WEIGHT = 2.0
REJECTED_OUTFIT_PENALTY = 3.0
RECENTLY_WORN_ITEM_PENALTY = 1.5
VARIETY_DAYS = 3
TASTE_DAYS = 28

DRESS_CODE_KEYWORDS: dict[DressCode, tuple[str, ...]] = {
    DressCode.FORMAL: ("wedding", "gala", "funeral", "opera", "black tie", "ball"),
    DressCode.BUSINESS: ("interview", "client", "board", "presentation", "conference", "court"),
    DressCode.SMART_CASUAL: ("dinner", "date", "theatre", "theater", "party", "meeting"),
    DressCode.SPORT: ("gym", "run", "yoga", "training", "football", "tennis", "swim", "hike"),
}

_KEYWORD_PATTERNS = {
    code: re.compile(r"\b(" + "|".join(map(re.escape, words)) + r")\b", re.IGNORECASE)
    for code, words in DRESS_CODE_KEYWORDS.items()
}


def infer_dress_code(appointment: Appointment) -> DressCode:
    if appointment.dress_code is not None:
        return appointment.dress_code
    for code, pattern in _KEYWORD_PATTERNS.items():
        if pattern.search(appointment.title):
            return code
    return DressCode.CASUAL


def required_dress_code(appointments: Sequence[Appointment] | None) -> DressCode | None:
    if not appointments:
        return None
    return max(infer_dress_code(appointment) for appointment in appointments)


def outfit_warmth(items: Sequence[ClothingItem]) -> float:
    """Mean warmth of the base layer plus the outerwear's warmth, from 1 to 10."""
    base = [i.details.warmth for i in items if i.category in _BASE_CATEGORIES]
    outer = sum(i.details.warmth for i in items if i.category is Category.OUTERWEAR)
    return sum(base) / len(base) + outer


def target_warmth(weather: DailyWeather) -> float:
    steps = (WARMEST_OUTFIT_TEMP_C - weather.mean_temp_c) / DEGREES_PER_WARMTH_STEP
    return min(10.0, max(1.0, 1.0 + steps))


_BASE_CATEGORIES = frozenset({Category.TOP, Category.BOTTOM, Category.ONE_PIECE})


@dataclass(frozen=True)
class _DaySignals:
    """What the rules need from a context, computed once per day."""

    weather: DailyWeather | None
    dress_code: DressCode | None
    item_taste: dict[ItemId, float]
    rejected: frozenset[Outfit]
    recently_worn: frozenset[ItemId]
    yesterday: Outfit | None

    @classmethod
    def of(cls, ctx: CurationContext) -> _DaySignals:
        past = [day for day in ctx.history if 0 < (ctx.day - day.day).days <= TASTE_DAYS]
        worn_days = [day for day in past if day.worn is not None]
        rejected = [outfit for day in past for outfit in day.rejected]
        recent = [day for day in worn_days if (ctx.day - day.day).days <= VARIETY_DAYS]
        yesterday = ctx.day - timedelta(days=1)
        return cls(
            weather=ctx.weather,
            dress_code=required_dress_code(ctx.appointments),
            item_taste=_item_taste(worn_days, rejected),
            rejected=frozenset(rejected),
            recently_worn=frozenset(i for day in recent if day.worn for i in day.worn.item_ids),
            yesterday=next((day.worn for day in worn_days if day.day == yesterday), None),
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


def _weather_fit(items: Sequence[ClothingItem], outfit: Outfit, day: _DaySignals) -> float:
    if day.weather is None:
        return 0.0
    score = -WEATHER_WEIGHT * abs(outfit_warmth(items) - target_warmth(day.weather))
    rainy = day.weather.precipitation_probability >= RAIN_PROBABILITY
    if rainy and not any(item.details.waterproof for item in items):
        score -= RAIN_PENALTY
    return score


def _occasion_fit(items: Sequence[ClothingItem], outfit: Outfit, day: _DaySignals) -> float:
    if day.dress_code is None:
        return 0.0
    unsuitable = sum(day.dress_code not in item.details.dress_codes for item in items)
    return -DRESS_CODE_PENALTY * unsuitable


def _taste(items: Sequence[ClothingItem], outfit: Outfit, day: _DaySignals) -> float:
    affinity = sum(day.item_taste.get(item.id, 0.0) for item in items) / len(items)
    penalty = REJECTED_OUTFIT_PENALTY if outfit in day.rejected else 0.0
    return TASTE_WEIGHT * affinity - penalty


def _variety(items: Sequence[ClothingItem], outfit: Outfit, day: _DaySignals) -> float:
    repeated = sum(item.id in day.recently_worn for item in items)
    return -RECENTLY_WORN_ITEM_PENALTY * repeated


SCORE_TERMS = (_weather_fit, _occasion_fit, _taste, _variety)


class RuleBasedCurator:
    """Satisfies the `OutfitCurator` port. The same context always gives the same ranking."""

    def candidates(self, ctx: CurationContext) -> Iterator[tuple[ItemId, ...]]:
        day = _DaySignals.of(ctx)
        ranked: list[tuple[float, Outfit]] = []
        for items in _combinations(ctx.available):
            outfit = Outfit.compose(items)
            if outfit == day.yesterday:
                continue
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
