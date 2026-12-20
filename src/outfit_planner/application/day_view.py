"""What a UI shows of a day, read only: its outfits, their items and the state of their images."""

from __future__ import annotations

from collections.abc import Mapping
from dataclasses import dataclass
from datetime import date
from enum import Enum

from outfit_planner.application.ports import (
    ImageStore,
    RenderFailed,
    Rendering,
    Renders,
    RenderState,
    SuggestionRepository,
    WardrobeRepository,
)
from outfit_planner.application.render_day_images import OutfitRender, PlanDayRenders
from outfit_planner.application.wardrobe import item_order
from outfit_planner.domain.context import Appointment, DailyWeather
from outfit_planner.domain.errors import DayNotFound
from outfit_planner.domain.outfit import Outfit, OutfitKey
from outfit_planner.domain.wardrobe import ClothingItem


class ImageState(Enum):
    READY = "ready"
    RENDERING = "rendering"
    FAILED = "failed"
    """The last render ended without an image; the next render run may start it again."""
    WAITING = "waiting"
    """No render under way and none failed: none started yet, or no image generator."""
    SKIPPED = "skipped"
    """Not drawn, because another outfit was worn that day."""


@dataclass(frozen=True)
class OutfitView:
    """One outfit of the current round. `number` is 1 to 3, as the user counts them."""

    number: int
    items: list[ClothingItem]
    key: OutfitKey
    image: ImageState
    worn: bool


@dataclass(frozen=True)
class DayView:
    """The day as a UI shows it. Items are listed in `item_order`.

    `worn_elsewhere` is the outfit worn when it is not one of the current three. `earlier`
    holds the outfits of the earlier rounds, the latest round first.
    """

    day: date
    weather: DailyWeather | None
    appointments: tuple[Appointment, ...] | None
    outfits: list[OutfitView]
    worn_elsewhere: list[ClothingItem] | None
    can_reroll: bool
    earlier: list[list[ClothingItem]]


@dataclass(frozen=True)
class GetDayView:
    plan: PlanDayRenders
    suggestions: SuggestionRepository
    wardrobe: WardrobeRepository
    images: ImageStore
    renders: Renders

    def __call__(self, day: date) -> DayView:
        suggestion = self.suggestions.get(day)
        if suggestion is None:
            raise DayNotFound(str(day))
        renders = self.renders.all()
        outfits = [
            OutfitView(
                number,
                sorted(render.items, key=item_order),
                render.key,
                self._image(render, renders),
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

        return DayView(
            day=day,
            weather=suggestion.weather,
            appointments=suggestion.appointments,
            outfits=outfits,
            worn_elsewhere=None if elsewhere is None else items(elsewhere),
            can_reroll=suggestion.worn is None,
            earlier=[items(outfit) for outfit in earlier],
        )

    def _image(self, render: OutfitRender, renders: Mapping[OutfitKey, RenderState]) -> ImageState:
        if self.images.get(render.key) is not None:
            return ImageState.READY
        match renders.get(render.key):
            case Rendering():
                return ImageState.RENDERING
            case _ if not render.wanted:
                return ImageState.SKIPPED
            case RenderFailed():
                return ImageState.FAILED
            case None:
                return ImageState.WAITING
