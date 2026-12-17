import logging
from datetime import date

from outfit_planner.application.ports import (
    ImageGenerationFailed,
    ImageStore,
    ItemPhotoStore,
    OutfitImageGenerator,
    SuggestionRepository,
    WardrobeRepository,
)
from outfit_planner.domain.errors import DayNotFound
from outfit_planner.domain.outfit import outfit_key

logger = logging.getLogger(__name__)


class RenderDayImages:
    """Renders an image for each outfit of the day's current round that has none yet.

    A failed render is logged and left for the next run.
    """

    def __init__(
        self,
        suggestions: SuggestionRepository,
        wardrobe: WardrobeRepository,
        photos: ItemPhotoStore,
        generator: OutfitImageGenerator,
        images: ImageStore,
    ) -> None:
        self._suggestions = suggestions
        self._wardrobe = wardrobe
        self._photos = photos
        self._generator = generator
        self._images = images

    def __call__(self, day: date) -> None:
        suggestion = self._suggestions.get(day)
        if suggestion is None:
            raise DayNotFound(f"no suggestion for {day}")
        for outfit in suggestion.current_round:
            items = list(self._wardrobe.get_many(outfit.item_ids).values())
            key = outfit_key(items)
            if self._images.get(key) is not None:
                continue
            try:
                image = self._generator.render([(i, self._photos.get(i.photo)) for i in items])
            except ImageGenerationFailed:
                logger.warning("Rendering outfit %s of %s failed", key, day, exc_info=True)
                continue
            self._images.put(key, image)
