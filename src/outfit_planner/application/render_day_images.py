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
    RenderJobs,
    SuggestionRepository,
    UserPhotoStore,
    WardrobeRepository,
)
from outfit_planner.application.wardrobe import item_order
from outfit_planner.domain.curation import DEFAULT_SETTINGS, CurationSettings, required_dress_code
from outfit_planner.domain.errors import DayNotFound
from outfit_planner.domain.outfit import Outfit, OutfitKey, outfit_key
from outfit_planner.domain.wardrobe import ClothingItem, DressCode

logger = logging.getLogger(__name__)


@dataclass(frozen=True)
class OutfitRender:
    """One outfit of the day's current round, with what its image shows and the key of it."""

    outfit: Outfit
    items: list[ClothingItem]
    key: OutfitKey


@dataclass(frozen=True)
class DayRenders:
    """The day's occasion, the user's photo and one `OutfitRender` per current outfit."""

    occasion: DressCode | None
    person: Image | None
    outfits: list[OutfitRender]


@dataclass(frozen=True)
class PlanDayRenders:
    """Works out what each outfit of the day's current round is rendered with: the user's
    photo and, only if `scene_from_appointments` is on, the dress code the day's appointments
    ask for (otherwise every image is set in a neutral scene). Both are part of each key."""

    wardrobe: WardrobeRepository
    suggestions: SuggestionRepository
    user_photo: UserPhotoStore
    settings: CurationSettings = DEFAULT_SETTINGS
    scene_from_appointments: bool = False

    def __call__(self, day: date) -> DayRenders:
        suggestion = self.suggestions.get(day)
        if suggestion is None:
            raise DayNotFound(str(day))
        occasion = (
            required_dress_code(suggestion.appointments, self.settings)
            if self.scene_from_appointments
            else None
        )
        user = self.user_photo.get()
        person_ref, person = (None, None) if user is None else user
        outfits: list[OutfitRender] = []
        for outfit in suggestion.current_round:
            items = self.wardrobe.get_many(outfit.item_ids)
            outfits.append(OutfitRender(outfit, items, outfit_key(items, occasion, person_ref)))
        return DayRenders(occasion, person, outfits)


@dataclass(frozen=True)
class Started:
    """What `RenderDayImages` did: renders started, and why others did not start."""

    started: int
    failures: list[str]


@dataclass(frozen=True)
class RenderDayImages:
    """Starts rendering each outfit of the day's current round that has no image and no
    render under way. It returns at once; `CollectImages` stores the images later."""

    plan: PlanDayRenders
    photos: ItemPhotoStore
    generator: OutfitImageGenerator
    images: ImageStore
    jobs: RenderJobs

    def __call__(self, day: date) -> Started:
        renders = self.plan(day)
        pending = self.jobs.pending()
        started = 0
        failures: list[str] = []
        for render in renders.outfits:
            if render.key in pending or self.images.get(render.key) is not None:
                continue
            references = [(item, self.photos.get(item.photo)) for item in render.items]
            try:
                job = self.generator.start(references, renders.occasion, renders.person)
            except ImageGenerationFailed as error:
                names = ", ".join(
                    item.details.name for item in sorted(render.items, key=item_order)
                )
                logger.warning("rendering %s did not start: %s", names, error)
                failures.append(str(error))
                continue
            self.jobs.put(render.key, job)
            started += 1
        return Started(started, failures)


@dataclass(frozen=True)
class Collected:
    stored: int
    failed: int
    pending: int


@dataclass(frozen=True)
class CollectImages:
    """Asks once about every render under way and stores the images that are ready. A render
    that ended without an image is dropped, so the next `RenderDayImages` starts it again.
    With nothing under way it does nothing, so a scheduler can run it every minute."""

    generator: OutfitImageGenerator
    images: ImageStore
    jobs: RenderJobs

    def __call__(self) -> Collected:
        stored = failed = pending = 0
        for key, job in self.jobs.pending().items():
            try:
                image = self.generator.check(job)
            except ImageGenerationFailed as error:
                logger.warning("rendering an outfit failed, started again later: %s", error)
                self.jobs.remove(key)
                failed += 1
                continue
            if image is None:
                pending += 1
                continue
            self.images.put(key, image)
            self.jobs.remove(key)
            stored += 1
        return Collected(stored, failed, pending)


@dataclass(frozen=True)
class GetOutfitImage:
    images: ImageStore

    def __call__(self, key: OutfitKey) -> Image | None:
        return self.images.get(key)
