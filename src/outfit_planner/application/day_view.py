"""What a UI shows of a day, read only: its outfits, their items and the state of their images."""

from __future__ import annotations

import dataclasses
from collections.abc import Container
from dataclasses import dataclass
from datetime import date
from enum import Enum

from outfit_planner.application.curate_day import load_context
from outfit_planner.application.ports import (
    ImageStore,
    RenderJobs,
    SuggestionRepository,
    WardrobeRepository,
)
from outfit_planner.application.render_day_images import PlanDayRenders
from outfit_planner.application.wardrobe import item_order
from outfit_planner.domain.context import Appointment, DailyWeather
from outfit_planner.domain.errors import DayNotFound
from outfit_planner.domain.outfit import Outfit, OutfitKey
from outfit_planner.domain.supply import Supply
from outfit_planner.domain.wardrobe import ClothingItem


class ImageState(Enum):
    READY = "ready"
    RENDERING = "rendering"
    WAITING = "waiting"
    """No render under way: none started yet, the last one failed, or no image generator."""


@dataclass(frozen=True)
class OutfitView:
    """One outfit of the current round. `number` counts from 1, as the user does."""

    number: int
    items: list[ClothingItem]
    key: OutfitKey
    image: ImageState
    worn: bool


@dataclass(frozen=True)
class DayView:
    """The day as a UI shows it. Items are listed in `item_order`.

    `worn_elsewhere` is the outfit worn when it is not one of the current ones. `earlier`
    holds the outfits of the earlier rounds, the latest round first. `supply` says how many
    outfits the wardrobe makes that day and how many are still new; a re-roll needs one.
    """

    day: date
    weather: DailyWeather | None
    appointments: tuple[Appointment, ...] | None
    outfits: list[OutfitView]
    worn_elsewhere: list[ClothingItem] | None
    can_reroll: bool
    earlier: list[list[ClothingItem]]
    supply: Supply


@dataclass(frozen=True)
class GetDaySupply:
    """What the wardrobe makes on a day, curated or not, counting what was offered that day."""

    wardrobe: WardrobeRepository
    suggestions: SuggestionRepository

    def __call__(self, day: date) -> Supply:
        suggestion = self.suggestions.get(day)
        ctx = load_context(self.wardrobe, self.suggestions, day, None, None)
        if suggestion is not None:
            ctx = dataclasses.replace(ctx, offered=suggestion.offered)
        return Supply.of(ctx)


@dataclass(frozen=True)
class GetDayView:
    plan: PlanDayRenders
    supply: GetDaySupply
    suggestions: SuggestionRepository
    wardrobe: WardrobeRepository
    images: ImageStore
    jobs: RenderJobs

    def __call__(self, day: date) -> DayView:
        suggestion = self.suggestions.get(day)
        if suggestion is None:
            raise DayNotFound(str(day))
        pending = self.jobs.pending()
        outfits = [
            OutfitView(
                number,
                sorted(render.items, key=item_order),
                render.key,
                self._image(render.key, pending),
                worn=suggestion.chosen_index == number - 1,
            )
            for number, render in enumerate(self.plan(day).outfits, start=1)
        ]
        earlier = [outfit for round_ in reversed(suggestion.rounds[:-1]) for outfit in round_]
        elsewhere = suggestion.worn if suggestion.chosen_index is None else None
        shown = [*earlier, *([elsewhere] if elsewhere else [])]
        loaded = self.wardrobe.get_many({item_id for each in shown for item_id in each.item_ids})
        by_id = {item.id: item for item in loaded}

        def items(outfit: Outfit) -> list[ClothingItem]:
            return sorted((by_id[item_id] for item_id in outfit.item_ids), key=item_order)

        supply = self.supply(day)
        return DayView(
            day=day,
            weather=suggestion.weather,
            appointments=suggestion.appointments,
            outfits=outfits,
            worn_elsewhere=None if elsewhere is None else items(elsewhere),
            can_reroll=suggestion.worn is None and supply.new > 0,
            earlier=[items(outfit) for outfit in earlier],
            supply=supply,
        )

    def _image(self, key: OutfitKey, pending: Container[OutfitKey]) -> ImageState:
        if self.images.get(key) is not None:
            return ImageState.READY
        return ImageState.RENDERING if key in pending else ImageState.WAITING
