"""Rule-based curation: enumerate wearable combinations and yield them best first."""

import re
from collections.abc import Iterator, Sequence
from datetime import timedelta
from itertools import product

from outfit_planner.domain.context import Appointment, CurationContext, DailyWeather
from outfit_planner.domain.outfit import BODY_CATEGORIES, Outfit
from outfit_planner.domain.wardrobe import MIN_WARMTH, Category, ClothingItem, DressCode, ItemId

# Weather fit.
TARGET_WARMTH_BY_TEMPERATURE: tuple[tuple[float, int], ...] = (
    (5.0, 5),
    (11.0, 4),
    (17.0, 3),
    (23.0, 2),
)
"""(highest mean of the day's min and max in °C, the warmth that fits it); warmer days take 1."""
OUTERWEAR_FROM_WARMTH = 3
"""Days whose target warmth is at least this call for outerwear, as do rainy days."""
RAIN_LIKELY_PCT = 50
WARMTH_MISMATCH_COST = 2.0
"""Per warmth level that the outfit's garments are off the target, on average."""
OUTERWEAR_MISMATCH_COST = 3.0
"""Outerwear missing on a day that calls for it, or worn on a day that does not."""
WATERPROOF_BONUS = 1.0
"""Per waterproof item when rain is likely."""

# Occasion fit.
DRESS_CODE_KEYWORDS: dict[DressCode, tuple[str, ...]] = {
    DressCode.FORMAL: ("wedding", "gala", "opera", "funeral", "ceremony", "black tie"),
    DressCode.BUSINESS: ("interview", "client", "board", "conference", "presentation", "pitch"),
    DressCode.SMART_CASUAL: ("dinner", "date", "theatre", "theater", "meeting", "office"),
    DressCode.SPORT: ("gym", "run", "running", "yoga", "tennis", "football", "hike", "workout"),
}
"""Keywords in an appointment's title or location that imply its dress code when none is set."""
OCCASION_MISMATCH_COST = 10.0
"""Per item that does not suit the day's strictest dress code."""

# Taste.
TASTE_BONUS = 2.0
"""Times the overlap (0 to 1) with the most similar outfit worn in the history."""
REJECTED_COST = 2.0
"""An outfit offered in the history but not worn."""

# Variety.
VARIETY_DAYS = 3
REPEAT_COST_BY_CATEGORY: dict[Category, float] = {
    Category.TOP: 2.0,
    Category.BOTTOM: 1.0,
    Category.ONE_PIECE: 2.0,
    Category.OUTERWEAR: 0.0,
    Category.SHOES: 0.5,
    Category.ACCESSORY: 0.0,
}
"""Per item worn in the last VARIETY_DAYS days; repeating a coat or a watch is fine."""
REPEATED_LOOK_COST = 3.0
"""An outfit whose top and bottom (or one-piece) a better-ranked outfit already shows,
so that three suggestions differ in more than shoes or an accessory."""

_KEYWORD_PATTERNS = tuple(
    (code, re.compile(r"\b(?:" + "|".join(map(re.escape, words)) + r")\b", re.IGNORECASE))
    for code, words in DRESS_CODE_KEYWORDS.items()
)


class RuleBasedCurator:
    """Satisfies the application's OutfitCurator port."""

    def candidates(self, ctx: CurationContext) -> Iterator[Outfit]:
        """Every wearable combination of the wardrobe except yesterday's outfit, best first."""
        yesterday = next(
            (s.worn for s in ctx.history if s.day == ctx.day - timedelta(days=1)), None
        )
        score = _Scorer(ctx)
        scored: list[tuple[float, Outfit, tuple[ClothingItem, ...]]] = []
        for items in _combinations(ctx.wardrobe):
            outfit = Outfit(tuple(item.id for item in items))
            if outfit != yesterday:
                scored.append((score(outfit, items), outfit, items))
        scored.sort(key=lambda s: (-s[0], s[1].item_ids))
        looks: set[frozenset[ItemId]] = set()
        ranked: list[tuple[float, Outfit]] = []
        for points, outfit, items in scored:
            look = frozenset(item.id for item in items if item.category in BODY_CATEGORIES)
            ranked.append((points - REPEATED_LOOK_COST if look in looks else points, outfit))
            looks.add(look)
        ranked.sort(key=lambda s: -s[0])
        for _, outfit in ranked:
            yield outfit


def _combinations(wardrobe: Sequence[ClothingItem]) -> Iterator[tuple[ClothingItem, ...]]:
    """Every top and bottom or one-piece, with each pair of shoes, with no or one outerwear,
    and with no or one accessory."""
    by_category = {c: [item for item in wardrobe if item.category is c] for c in Category}
    bodies: list[tuple[ClothingItem, ...]] = [
        *product(by_category[Category.TOP], by_category[Category.BOTTOM]),
        *((item,) for item in by_category[Category.ONE_PIECE]),
    ]
    outerwear = [(), *((item,) for item in by_category[Category.OUTERWEAR])]
    accessories = [(), *((item,) for item in by_category[Category.ACCESSORY])]
    for body, shoes, outer, accessory in product(
        bodies, by_category[Category.SHOES], outerwear, accessories
    ):
        yield (*body, shoes, *outer, *accessory)


class _Scorer:
    """Scores outfits for one context; higher is better."""

    def __init__(self, ctx: CurationContext) -> None:
        weather = ctx.weather
        self._target = None if weather is None else _target_warmth(weather)
        self._rain = weather is not None and weather.precipitation_pct >= RAIN_LIKELY_PCT
        self._wants_outerwear = (
            None if self._target is None else self._target >= OUTERWEAR_FROM_WARMTH or self._rain
        )
        self._dress_code = _strictest_dress_code(ctx.appointments)
        self._worn = [frozenset(s.worn.item_ids) for s in ctx.history if s.worn is not None]
        self._worn_lately = frozenset(
            item_id
            for s in ctx.history
            if s.worn is not None and (ctx.day - s.day).days <= VARIETY_DAYS
            for item_id in s.worn.item_ids
        )
        self._rejected = frozenset(outfit for s in ctx.history for outfit in s.rejected)
        self._item_points = {item.id: self._item_points_of(item) for item in ctx.wardrobe}

    def __call__(self, outfit: Outfit, items: Sequence[ClothingItem]) -> float:
        points = sum(self._item_points[item.id] for item in items)
        if self._target is not None:
            garments = [item for item in items if item.category is not Category.ACCESSORY]
            off = sum(abs(item.warmth - self._target) for item in garments) / len(garments)
            points -= WARMTH_MISMATCH_COST * off
        if self._wants_outerwear is not None:
            has_outerwear = any(item.category is Category.OUTERWEAR for item in items)
            if has_outerwear != self._wants_outerwear:
                points -= OUTERWEAR_MISMATCH_COST
        if self._worn:
            ids = frozenset(outfit.item_ids)
            points += TASTE_BONUS * max(len(ids & worn) / len(ids | worn) for worn in self._worn)
        if outfit in self._rejected:
            points -= REJECTED_COST
        return points

    def _item_points_of(self, item: ClothingItem) -> float:
        points = 0.0
        if self._rain and item.waterproof:
            points += WATERPROOF_BONUS
        if self._dress_code is not None and self._dress_code not in item.dress_codes:
            points -= OCCASION_MISMATCH_COST
        if item.id in self._worn_lately:
            points -= REPEAT_COST_BY_CATEGORY[item.category]
        return points


def _target_warmth(weather: DailyWeather) -> int:
    mean = (weather.min_temp_c + weather.max_temp_c) / 2
    return next(
        (warmth for upper, warmth in TARGET_WARMTH_BY_TEMPERATURE if mean <= upper), MIN_WARMTH
    )


def _strictest_dress_code(appointments: Sequence[Appointment] | None) -> DressCode | None:
    codes = [_dress_code(a) for a in appointments or ()]
    return max((code for code in codes if code is not None), default=None)


def _dress_code(appointment: Appointment) -> DressCode | None:
    if appointment.dress_code is not None:
        return appointment.dress_code
    text = f"{appointment.title} {appointment.location or ''}"
    return max((code for code, pattern in _KEYWORD_PATTERNS if pattern.search(text)), default=None)
