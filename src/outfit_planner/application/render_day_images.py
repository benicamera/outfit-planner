from __future__ import annotations

import logging
from dataclasses import dataclass
from datetime import date

from outfit_planner.application.ports import (
    Image,
    ImageGenerationFailed,
    ImageStore,
    ItemPhotoStore,
    OutfitImageGenerator,
    SuggestionRepository,
    WardrobeRepository,
)
from outfit_planner.domain.errors import DayNotFound
from outfit_planner.domain.outfit import OutfitKey, outfit_key

logger = logging.getLogger(__name__)


@dataclass(frozen=True)
class RenderDayImages:
    """Renders each outfit of the day's current round that has no image yet."""

    wardrobe: WardrobeRepository
    suggestions: SuggestionRepository
    photos: ItemPhotoStore
    generator: OutfitImageGenerator
    images: ImageStore

    def __call__(self, day: date) -> None:
        suggestion = self.suggestions.get(day)
        if suggestion is None:
            raise DayNotFound(str(day))
        for outfit in suggestion.current_round:
            items = self.wardrobe.get_many(outfit.item_ids)
            key = outfit_key(items)
            if self.images.get(key) is not None:
                continue
            references = [(item, self.photos.get(item.photo)) for item in items]
            try:
                image = self.generator.generate(references)
            except ImageGenerationFailed:
                logger.warning("rendering outfit %s failed, left for the next run", key)
                continue
            self.images.put(key, image)


@dataclass(frozen=True)
class GetOutfitImage:
    images: ImageStore

    def __call__(self, key: OutfitKey) -> Image | None:
        return self.images.get(key)
