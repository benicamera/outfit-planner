from __future__ import annotations

import dataclasses
from collections.abc import Collection, Iterable, Iterator
from dataclasses import dataclass
from datetime import date

from outfit_planner.domain.context import Appointment, CurationContext, DailyWeather
from outfit_planner.domain.errors import (
    AlreadyWorn,
    DomainError,
    InvalidChoice,
    InvalidOutfit,
    NotEnoughOutfits,
)
from outfit_planner.domain.outfit import Outfit
from outfit_planner.domain.wardrobe import ItemId

OUTFITS_PER_ROUND = 3

Candidate = Collection[ItemId]
Round = tuple[Outfit, Outfit, Outfit]


@dataclass(frozen=True)
class DailySuggestion:
    """The one record of a day: every round offered, its context, and what was worn."""

    day: date
    rounds: tuple[Round, ...]
    weather: DailyWeather | None
    appointments: tuple[Appointment, ...] | None
    worn: Outfit | None = None

    def __post_init__(self) -> None:
        if not self.rounds:
            raise DomainError("a day has at least one round")

    @classmethod
    def start(cls, ctx: CurationContext, candidates: Iterable[Candidate]) -> DailySuggestion:
        first = _pick_round(ctx, candidates, already_offered=frozenset())
        return cls(ctx.day, (first,), ctx.weather, ctx.appointments)

    def reroll(self, ctx: CurationContext, candidates: Iterable[Candidate]) -> DailySuggestion:
        if self.worn is not None:
            raise AlreadyWorn(f"{self.day} is settled")
        if ctx.day != self.day:
            raise DomainError(f"context is for {ctx.day}, the day is {self.day}")
        new_round = _pick_round(ctx, candidates, already_offered=self.offered)
        return dataclasses.replace(self, rounds=(*self.rounds, new_round))

    def choose(self, index: int) -> DailySuggestion:
        if not 0 <= index < OUTFITS_PER_ROUND:
            raise InvalidChoice(f"choose 0 to {OUTFITS_PER_ROUND - 1}, got {index}")
        return dataclasses.replace(self, worn=self.current_round[index])

    def wear(self, outfit: Outfit) -> DailySuggestion:
        return dataclasses.replace(self, worn=outfit)

    @property
    def current_round(self) -> Round:
        return self.rounds[-1]

    @property
    def offered(self) -> frozenset[Outfit]:
        return frozenset(outfit for round_ in self.rounds for outfit in round_)

    @property
    def chosen_index(self) -> int | None:
        """Index in the current round of what was worn, if it was a suggestion."""
        if self.worn in self.current_round:
            return self.current_round.index(self.worn)
        return None

    @property
    def rejected(self) -> frozenset[Outfit]:
        return self.offered - {self.worn} if self.worn else self.offered


def _pick_round(
    ctx: CurationContext, candidates: Iterable[Candidate], already_offered: frozenset[Outfit]
) -> Round:
    """The first three offerable candidates, at least one of them a combination never worn.

    A worn candidate that would fill the last slot of a round with nothing new waits as the
    fallback for a wardrobe that has no new combination left."""

    def is_new(outfit: Outfit) -> bool:
        return ctx.combination(outfit) not in ctx.worn_combinations

    picked: list[Outfit] = []
    fallback: Outfit | None = None
    for outfit in _offerable(ctx, candidates, already_offered):
        last_slot = len(picked) == OUTFITS_PER_ROUND - 1
        if last_slot and not is_new(outfit) and not any(map(is_new, picked)):
            fallback = fallback or outfit
            continue
        picked.append(outfit)
        if len(picked) == OUTFITS_PER_ROUND:
            break
    if len(picked) == OUTFITS_PER_ROUND - 1 and fallback is not None:
        picked.append(fallback)
    if len(picked) < OUTFITS_PER_ROUND:
        raise NotEnoughOutfits(f"found {len(picked)} new outfits, need {OUTFITS_PER_ROUND}")
    return (picked[0], picked[1], picked[2])


def _offerable(
    ctx: CurationContext, candidates: Iterable[Candidate], already_offered: frozenset[Outfit]
) -> Iterator[Outfit]:
    """Distinct valid outfits of available items, not offered earlier that day."""
    active = {item.id: item for item in ctx.available}
    seen = set(already_offered)
    for candidate in candidates:
        if not all(item_id in active for item_id in candidate):
            continue
        try:
            outfit = Outfit.compose(active[item_id] for item_id in candidate)
        except InvalidOutfit:
            continue
        if outfit not in seen:
            seen.add(outfit)
            yield outfit
