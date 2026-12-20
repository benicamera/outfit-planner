"""What a UI shows of a day, read only: its outfits, their items and the state of their images."""

from __future__ import annotations

import dataclasses
from collections.abc import Mapping
from dataclasses import dataclass
from datetime import date
from enum import Enum

from outfit_planner.application.curate_day import load_context
from outfit_planner.application.ports import (
    ImageStore,
    RenderFailed,
    Rendering,
    Renders,
    RenderState,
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
    FAILED = "failed"
    """The last render ended without an image; the next render run may start it again."""
    WAITING = "waiting"
    """No render under way and none failed: none started yet, or no image generator."""


@dataclass(frozen=True)
class OutfitView:
    """One outfit of a round. `number` is its place in the round, counting from 1 as the
    user does."""

    number: int
    items: list[ClothingItem]
    key: OutfitKey
    image: ImageState
    worn: bool


@dataclass(frozen=True)
class DayView:
    """The day as a UI shows it. Items are listed in `item_order`.

    `worn_elsewhere` is the outfit worn when it is not one of the current ones. `earlier`
    holds the outfits of the earlier rounds, the latest round first. Their images are not
    drawn for them, so one is ready only if it was drawn while its round was current.
    `supply` says how many outfits the wardrobe makes that day and how many are still new;
    a re-roll needs one.
    """

    day: date
    weather: DailyWeather | None
    appointments: tuple[Appointment, ...] | None
    outfits: list[OutfitView]
    worn_elsewhere: list[ClothingItem] | None
    can_reroll: bool
    earlier: list[OutfitView]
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
    renders: Renders

    def __call__(self, day: date) -> DayView:
        suggestion = self.suggestions.get(day)
        if suggestion is None:
            raise DayNotFound(str(day))
        planned = self.plan(day)
        renders = self.renders.all()
        elsewhere = suggestion.worn if suggestion.chosen_index is None else None
        shown = [*suggestion.offered, *([elsewhere] if elsewhere else [])]
        loaded = self.wardrobe.get_many({item_id for each in shown for item_id in each.item_ids})
        by_id = {item.id: item for item in loaded}

        def items(outfit: Outfit) -> list[ClothingItem]:
            return sorted((by_id[item_id] for item_id in outfit.item_ids), key=item_order)

        def view(number: int, outfit: Outfit, key: OutfitKey) -> OutfitView:
            image = self._image(key, renders)
            return OutfitView(number, items(outfit), key, image, worn=outfit == suggestion.worn)

        supply = self.supply(day)
        return DayView(
            day=day,
            weather=suggestion.weather,
            appointments=suggestion.appointments,
            outfits=[
                view(number, render.outfit, render.key)
                for number, render in enumerate(planned.outfits, start=1)
            ],
            worn_elsewhere=None if elsewhere is None else items(elsewhere),
            can_reroll=suggestion.worn is None and supply.new > 0,
            earlier=[
                view(number, outfit, planned.key(items(outfit)))
                for round_ in reversed(suggestion.rounds[:-1])
                for number, outfit in enumerate(round_, start=1)
            ],
            supply=supply,
        )

    def _image(self, key: OutfitKey, renders: Mapping[OutfitKey, RenderState]) -> ImageState:
        if self.images.get(key) is not None:
            return ImageState.READY
        match renders.get(key):
            case Rendering():
                return ImageState.RENDERING
            case RenderFailed():
                return ImageState.FAILED
            case None:
                return ImageState.WAITING
