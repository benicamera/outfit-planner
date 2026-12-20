from __future__ import annotations

import dataclasses
from collections.abc import Collection, Iterable
from dataclasses import dataclass
from datetime import date

from outfit_planner.domain.context import Appointment, CurationContext, DailyWeather
from outfit_planner.domain.errors import (
    AlreadyWorn,
    DomainError,
    InvalidChoice,
    InvalidOutfit,
    NotEnoughOutfits,
    NothingToUndo,
)
from outfit_planner.domain.outfit import Outfit
from outfit_planner.domain.wardrobe import ItemId

OUTFITS_PER_ROUND = 3
"""The most outfits a round offers. A wardrobe that makes fewer new ones offers what it has."""

Candidate = Collection[ItemId]
Round = tuple[Outfit, ...]
"""One to `OUTFITS_PER_ROUND` distinct outfits."""


@dataclass(frozen=True)
class DailySuggestion:
    """The one record of a day: every round offered, its context, and what was worn.

    `rounds` are the rounds that stand, oldest first; the last is the one the user sees.
    `withdrawn` holds the rounds a re-roll offered and an undo took back. They no longer
    show, but they were offered: a re-roll never offers them again and they count as
    rejected.
    """

    day: date
    rounds: tuple[Round, ...]
    weather: DailyWeather | None
    appointments: tuple[Appointment, ...] | None
    worn: Outfit | None = None
    withdrawn: tuple[Round, ...] = ()

    def __post_init__(self) -> None:
        if not self.rounds:
            raise DomainError("a day has at least one round")
        if not all(1 <= len(each) <= OUTFITS_PER_ROUND for each in (*self.rounds, *self.withdrawn)):
            raise DomainError(f"a round has one to {OUTFITS_PER_ROUND} outfits")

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
        count = len(self.current_round)
        if not 0 <= index < count:
            offer = "only outfit 1 is" if count == 1 else f"outfits 1 to {count} are"
            raise InvalidChoice(f"{offer} on offer, not {index + 1}")
        return dataclasses.replace(self, worn=self.current_round[index])

    def wear(self, outfit: Outfit) -> DailySuggestion:
        return dataclasses.replace(self, worn=outfit)

    def undo_choice(self) -> DailySuggestion:
        """Forgets what was worn, chosen or recorded, so the day is unsettled again."""
        if self.worn is None:
            raise NothingToUndo(f"nothing is worn on {self.day}")
        return dataclasses.replace(self, worn=None)

    def undo_reroll(self) -> DailySuggestion:
        """Brings back the round before the current one. The current round is withdrawn, not
        dropped, so it stays offered and a re-roll draws past it."""
        if self.worn is not None:
            raise AlreadyWorn(f"{self.day} is settled")
        if len(self.rounds) == 1:
            raise NothingToUndo(f"{self.day} has no re-roll to undo")
        return dataclasses.replace(
            self, rounds=self.rounds[:-1], withdrawn=(*self.withdrawn, self.current_round)
        )

    @property
    def current_round(self) -> Round:
        return self.rounds[-1]

    @property
    def offered(self) -> frozenset[Outfit]:
        return frozenset(outfit for round_ in (*self.rounds, *self.withdrawn) for outfit in round_)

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
    """The first `OUTFITS_PER_ROUND` candidates that are new, distinct, valid outfits of
    available items, or as many as there are."""
    active = {item.id: item for item in ctx.available}
    picked: list[Outfit] = []
    for candidate in candidates:
        if not all(item_id in active for item_id in candidate):
            continue
        try:
            outfit = Outfit.compose(active[item_id] for item_id in candidate)
        except InvalidOutfit:
            continue
        if outfit in already_offered or outfit in picked:
            continue
        picked.append(outfit)
        if len(picked) == OUTFITS_PER_ROUND:
            break
    if not picked:
        raise NotEnoughOutfits(
            f"you have seen every outfit your wardrobe makes for {ctx.day}"
            if already_offered
            else f"your wardrobe makes no outfit for {ctx.day}"
        )
    return tuple(picked)
