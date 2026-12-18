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
    UserPhotoStore,
    WardrobeRepository,
)
from outfit_planner.domain.curation import DEFAULT_SETTINGS, CurationSettings, required_dress_code
from outfit_planner.domain.errors import DayNotFound
from outfit_planner.domain.outfit import OutfitKey, outfit_key

logger = logging.getLogger(__name__)


@dataclass(frozen=True)
class RenderDayImages:
    """Renders each outfit of the day's current round that has no image yet, worn by the
    user when they set a photo of themselves, in a scene for the dress code that the day's
    appointments ask for."""

    wardrobe: WardrobeRepository
    suggestions: SuggestionRepository
    photos: ItemPhotoStore
    generator: OutfitImageGenerator
    images: ImageStore
    user_photo: UserPhotoStore
    settings: CurationSettings = DEFAULT_SETTINGS

    def __call__(self, day: date) -> None:
        suggestion = self.suggestions.get(day)
        if suggestion is None:
            raise DayNotFound(str(day))
        occasion = required_dress_code(suggestion.appointments, self.settings)
        user = self.user_photo.get()
        person_ref, person = (None, None) if user is None else user
        for outfit in suggestion.current_round:
            items = self.wardrobe.get_many(outfit.item_ids)
            key = outfit_key(items, occasion, person_ref)
            if self.images.get(key) is not None:
                continue
            references = [(item, self.photos.get(item.photo)) for item in items]
            try:
                image = self.generator.generate(references, occasion, person)
            except ImageGenerationFailed:
                logger.warning("rendering outfit %s failed, left for the next run", key)
                continue
            self.images.put(key, image)


@dataclass(frozen=True)
class GetOutfitImage:
    images: ImageStore

    def __call__(self, key: OutfitKey) -> Image | None:
        return self.images.get(key)
