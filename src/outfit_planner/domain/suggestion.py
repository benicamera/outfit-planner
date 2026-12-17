"""The one record of a day: every round offered, its context and what was worn."""

from collections.abc import Iterable, Set
from dataclasses import dataclass, replace
from datetime import date

from outfit_planner.domain.context import Appointment, CurationContext, DailyWeather
from outfit_planner.domain.errors import AlreadyWorn, InvalidChoice, InvalidOutfit, NotEnoughOutfits
from outfit_planner.domain.outfit import Outfit

type Round = tuple[Outfit, Outfit, Outfit]


@dataclass(frozen=True, slots=True)
class DailySuggestion:
    day: date
    rounds: tuple[Round, *tuple[Round, ...]]
    """Every round offered this day, oldest first; the last is what the user sees."""
    weather: DailyWeather | None
    appointments: tuple[Appointment, ...] | None
    worn: Outfit | None = None

    @classmethod
    def start(cls, ctx: CurationContext, candidates: Iterable[Outfit]) -> "DailySuggestion":
        first = _pick_round(ctx, candidates, offered=frozenset())
        return cls(day=ctx.day, rounds=(first,), weather=ctx.weather, appointments=ctx.appointments)

    def reroll(self, ctx: CurationContext, candidates: Iterable[Outfit]) -> "DailySuggestion":
        """Adds a round of three outfits not offered earlier this day."""
        if self.worn is not None:
            raise AlreadyWorn(f"{self.day} already has a worn outfit")
        new = _pick_round(ctx, candidates, offered=frozenset(self.offered))
        return replace(self, rounds=(*self.rounds, new))

    def choose(self, index: int) -> "DailySuggestion":
        if not 0 <= index < len(self.current_round):
            raise InvalidChoice(f"no outfit {index} in the current round")
        return replace(self, worn=self.current_round[index])

    def wear(self, outfit: Outfit) -> "DailySuggestion":
        """Records an outfit the user wore instead of a suggestion."""
        return replace(self, worn=outfit)

    @property
    def current_round(self) -> Round:
        return self.rounds[-1]

    @property
    def offered(self) -> tuple[Outfit, ...]:
        return tuple(outfit for round_ in self.rounds for outfit in round_)

    @property
    def chosen_index(self) -> int | None:
        """The index in the current round of the worn outfit, if it is one of them."""
        if self.worn in self.current_round:
            return self.current_round.index(self.worn)
        return None

    @property
    def rejected(self) -> tuple[Outfit, ...]:
        return tuple(outfit for outfit in self.offered if outfit != self.worn)


def _pick_round(ctx: CurationContext, candidates: Iterable[Outfit], offered: Set[Outfit]) -> Round:
    """The first three candidates that are new, distinct and wearable from active items."""
    wardrobe = {item.id: item for item in ctx.wardrobe}
    taken = set(offered)
    picked: list[Outfit] = []
    for candidate in candidates:
        if candidate in taken or not all(i in wardrobe for i in candidate.item_ids):
            continue
        try:
            outfit = Outfit.compose(wardrobe[i] for i in candidate.item_ids)
        except InvalidOutfit:
            continue
        taken.add(outfit)
        picked.append(outfit)
        if len(picked) == 3:
            return (picked[0], picked[1], picked[2])
    raise NotEnoughOutfits(f"found {len(picked)} of three new outfits for {ctx.day}")
