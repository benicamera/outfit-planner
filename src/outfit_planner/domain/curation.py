"""Rule-based curation: suitable outfits for the day, drawn by the user's taste.

The curator keeps the combinations that suit the weather and the day's dress code, scores
each by what the user wore before, and draws three of them at random, weighted by score.
The combinations leave accessories out. Accessories are optional, and no rule below
scores them, so adding them would only multiply the search by their number.
"""

from __future__ import annotations

import itertools
import math
import random
import re
from collections import Counter
from collections.abc import Iterable, Iterator, Mapping, Sequence
from dataclasses import dataclass, field
from functools import cached_property

from outfit_planner.domain.context import Appointment, CurationContext, DailyWeather
from outfit_planner.domain.errors import InvalidSettings
from outfit_planner.domain.outfit import Outfit
from outfit_planner.domain.suggestion import OUTFITS_PER_ROUND, DailySuggestion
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
    fit_tolerance: float = 1.5
    most_chosen_factor: float = 1.3
    least_chosen_factor: float = 0.1
    dress_code_keywords: Mapping[DressCode, tuple[str, ...]] = field(
        default_factory=lambda: dict(DEFAULT_DRESS_CODE_KEYWORDS)
    )

    def __post_init__(self) -> None:
        if self.degrees_per_warmth_step <= 0:
            raise InvalidSettings("degrees_per_warmth_step must be above 0")
        if not 0 <= self.rain_probability <= 100:
            raise InvalidSettings("rain_probability is a percentage")
        if self.fit_tolerance < 0:
            raise InvalidSettings("fit_tolerance cannot be negative")
        if not 0 <= self.least_chosen_factor <= self.most_chosen_factor:
            raise InvalidSettings("least_chosen_factor must lie between 0 and most_chosen_factor")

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


Pair = frozenset[ItemId]


@dataclass(frozen=True)
class Taste:
    """What the worn outfits say: points per item and a factor per pair of items.

    An item earns a point each time it is worn. Pairs worn together are ranked by how often
    (equal counts share a rank), and their factor falls linearly from `most_chosen_factor`
    for the first rank to `least_chosen_factor` for the last. A pair never worn together
    has no factor, which counts as 1."""

    item_points: Mapping[ItemId, int]
    pair_factors: Mapping[Pair, float]

    @classmethod
    def learn(cls, history: Iterable[DailySuggestion], settings: CurationSettings) -> Taste:
        worn = [day.worn.item_ids for day in history if day.worn]
        points = Counter(item_id for item_ids in worn for item_id in item_ids)
        together = Counter(pair for item_ids in worn for pair in _pairs(item_ids))
        ranks = sorted(set(together.values()), reverse=True)
        rank = {count: index for index, count in enumerate(ranks)}
        step = (settings.most_chosen_factor - settings.least_chosen_factor) / max(len(ranks) - 1, 1)
        factors = {
            pair: settings.most_chosen_factor - step * rank[count]
            for pair, count in together.items()
        }
        return cls(points, factors)

    def score(self, outfit: Outfit) -> float:
        """Each item's points times the factors of its pairs with the other items, summed:
        B = A1 x C12 x C13 + A2 x C12 x C23 + A3 x C13 x C23 for three items."""
        return sum(
            self.item_points.get(item_id, 0)
            * math.prod(
                self.pair_factors.get(frozenset((item_id, other)), 1.0)
                for other in outfit.item_ids
                if other != item_id
            )
            for item_id in outfit.item_ids
        )


def _pairs(item_ids: Sequence[ItemId]) -> Iterator[Pair]:
    return (frozenset(pair) for pair in itertools.combinations(item_ids, 2))


def _fit(items: Sequence[ClothingItem], ctx: CurationContext, settings: CurationSettings) -> float:
    """How well the outfit suits the day: 0 at best, lower for each miss."""
    score = 0.0
    if ctx.weather is not None:
        miss = abs(outfit_warmth(items) - target_warmth(ctx.weather, settings))
        score -= settings.weather_weight * miss
        rainy = ctx.weather.precipitation_probability >= settings.rain_probability
        if rainy and not any(item.details.waterproof for item in items):
            score -= settings.rain_penalty
    dress_code = required_dress_code(ctx.appointments, settings)
    if dress_code is not None:
        unsuitable = sum(dress_code not in item.details.dress_codes for item in items)
        score -= settings.dress_code_penalty * unsuitable
    return score


@dataclass(frozen=True)
class RuleBasedCurator:
    """Satisfies the `OutfitCurator` port. The same context always gives the same outfits.

    It proposes only outfits that suit the day, within `fit_tolerance` of the best fit (at
    least three, if the wardrobe has them), leaving out those offered earlier that day. The
    first three are drawn by taste; the rest follow, best score first."""

    settings: CurationSettings = DEFAULT_SETTINGS

    def candidates(self, ctx: CurationContext) -> Iterator[tuple[ItemId, ...]]:
        suitable = self._suitable(ctx)
        taste = Taste.learn(ctx.history, self.settings)
        scores = {outfit: taste.score(outfit) for outfit in suitable}
        ranked = sorted(suitable, key=lambda outfit: (-scores[outfit], outfit.item_ids))
        drawn = _draw(ranked, scores, random.Random(f"{ctx.day}/{len(ctx.offered)}"))
        rest = (outfit for outfit in ranked if outfit not in drawn)
        return (outfit.item_ids for outfit in itertools.chain(drawn, rest))

    def _suitable(self, ctx: CurationContext) -> list[Outfit]:
        fits = sorted(
            (
                (_fit(items, ctx, self.settings), outfit)
                for items in _combinations(ctx.available)
                if (outfit := Outfit.compose(items)) not in ctx.offered
            ),
            key=lambda fit: (-fit[0], fit[1].item_ids),
        )
        if not fits:
            return []
        good_enough = fits[0][0] - self.settings.fit_tolerance
        within = [outfit for fit, outfit in fits if fit >= good_enough]
        if len(within) >= OUTFITS_PER_ROUND:
            return within
        return [outfit for _, outfit in fits[:OUTFITS_PER_ROUND]]


def _draw(ranked: list[Outfit], scores: Mapping[Outfit, float], rng: random.Random) -> list[Outfit]:
    """Three outfits from `ranked` (best first): two drawn by score, the third by halves.

    The upper half holds the better half of the ranking, the median included. If the first
    two are both in the upper half, the third comes from the lower half, drawn evenly, so
    that outfits with no score yet get offered too. If both are in the lower half, the third
    is drawn by score from the upper half. Otherwise it is drawn by score from all the rest.
    """
    upper = frozenset(ranked[: (len(ranked) + 1) // 2])
    drawn: list[Outfit] = []
    for _ in range(min(2, len(ranked))):
        drawn.append(_pick([outfit for outfit in ranked if outfit not in drawn], scores, rng))
    left = [outfit for outfit in ranked if outfit not in drawn]
    if not left:
        return drawn
    lower_left = [outfit for outfit in left if outfit not in upper]
    upper_left = [outfit for outfit in left if outfit in upper]
    if all(outfit in upper for outfit in drawn) and lower_left:
        third = rng.choice(lower_left)
    elif not any(outfit in upper for outfit in drawn) and upper_left:
        third = _pick(upper_left, scores, rng)
    else:
        third = _pick(left, scores, rng)
    return [*drawn, third]


def _pick(pool: list[Outfit], scores: Mapping[Outfit, float], rng: random.Random) -> Outfit:
    """One outfit, as likely as its share of the pool's score; evenly if none has a score."""
    weights = [scores[outfit] for outfit in pool]
    if sum(weights) <= 0:
        return rng.choice(pool)
    return rng.choices(pool, weights)[0]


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
