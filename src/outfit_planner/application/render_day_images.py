from __future__ import annotations

import logging
from collections.abc import Iterable
from dataclasses import dataclass
from datetime import date, datetime, timedelta

from outfit_planner.application.ports import (
    Clock,
    FailureReason,
    Image,
    ImageGenerationFailed,
    ImageStore,
    ItemPhotoStore,
    OutfitImageGenerator,
    PhotoUnavailable,
    RenderFailed,
    Rendering,
    Renders,
    RenderState,
    SuggestionRepository,
    UserPhotoStore,
    WardrobeRepository,
)
from outfit_planner.domain.curation import DEFAULT_SETTINGS, CurationSettings, required_dress_code
from outfit_planner.domain.errors import DayNotFound
from outfit_planner.domain.outfit import Outfit, OutfitKey, outfit_key
from outfit_planner.domain.wardrobe import ClothingItem, DressCode, PhotoRef

logger = logging.getLogger(__name__)

FAILURES_KEPT = timedelta(days=1)
"""How long a failed render is remembered, so the record of renders stays small."""


@dataclass(frozen=True)
class OutfitRender:
    """One outfit of the day's current round, with what its image shows and the key of it."""

    outfit: Outfit
    items: list[ClothingItem]
    key: OutfitKey


@dataclass(frozen=True)
class DayRenders:
    """The day's scene (its occasion and the user's photo, with the photo's hash) and one
    `OutfitRender` per current outfit."""

    occasion: DressCode | None
    person: Image | None
    person_ref: PhotoRef | None
    outfits: list[OutfitRender]

    def key(self, items: Iterable[ClothingItem]) -> OutfitKey:
        """The key of the image of `items` in the day's scene, such as an earlier outfit's."""
        return outfit_key(items, self.occasion, self.person_ref)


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
        return DayRenders(occasion, person, person_ref, outfits)


@dataclass(frozen=True)
class Started:
    """What `RenderDayImages` did: how many renders started, and how the others failed."""

    started: int
    failures: list[RenderFailed]


@dataclass(frozen=True)
class RenderDayImages:
    """Starts rendering each outfit of the day's current round that has no image and no
    render under way, a failed one included. It returns at once; `CollectImages` stores the
    images later. An outfit that cannot start is recorded as failed, and the others still
    start."""

    plan: PlanDayRenders
    photos: ItemPhotoStore
    generator: OutfitImageGenerator
    images: ImageStore
    renders: Renders
    clock: Clock

    def __call__(self, day: date) -> Started:
        planned = self.plan(day)
        states = self.renders.all()
        started = 0
        failures: list[RenderFailed] = []
        for render in planned.outfits:
            under_way = isinstance(states.get(render.key), Rendering)
            if under_way or self.images.get(render.key) is not None:
                continue
            state = self._start(render, planned)
            self.renders.put(render.key, state)
            if isinstance(state, Rendering):
                started += 1
            else:
                logger.warning("rendering outfit %s did not start: %s", render.key, state.detail)
                failures.append(state)
        return Started(started, failures)

    def _start(self, render: OutfitRender, planned: DayRenders) -> RenderState:
        now = self.clock.now()
        references: list[tuple[ClothingItem, Image]] = []
        for item in render.items:
            try:
                references.append((item, self.photos.get(item.photo)))
            except PhotoUnavailable:
                detail = f"the photo of {item.details.name} cannot be read"
                return RenderFailed(FailureReason.PHOTO_UNAVAILABLE, detail, now)
        try:
            job = self.generator.start(references, planned.occasion, planned.person)
        except ImageGenerationFailed as error:
            return RenderFailed(FailureReason.NOT_STARTED, str(error), now)
        return Rendering(job, now)


@dataclass(frozen=True)
class Collected:
    stored: int
    failed: int
    pending: int


@dataclass(frozen=True)
class CollectImages:
    """Asks once about every render under way and stores the images that are ready. A render
    that ended without an image, or is still not done after `timeout`, is recorded as failed,
    so the next `RenderDayImages` starts it again. A failure is forgotten after
    `FAILURES_KEPT`. With nothing under way it asks nothing, so a scheduler can run it every
    minute."""

    generator: OutfitImageGenerator
    images: ImageStore
    renders: Renders
    clock: Clock
    timeout: timedelta

    def __call__(self) -> Collected:
        now = self.clock.now()
        stored = failed = pending = 0
        for key, state in self.renders.all().items():
            if isinstance(state, RenderFailed):
                if now - state.at >= FAILURES_KEPT:
                    self.renders.remove(key)
                continue
            match self._check(state, now):
                case Image() as image:
                    self.images.put(key, image)
                    self.renders.remove(key)
                    stored += 1
                case RenderFailed() as failure:
                    logger.warning("rendering outfit %s failed: %s", key, failure.detail)
                    self.renders.put(key, failure)
                    failed += 1
                case None:
                    pending += 1
        return Collected(stored, failed, pending)

    def _check(self, render: Rendering, now: datetime) -> Image | RenderFailed | None:
        try:
            image = self.generator.check(render.job)
        except ImageGenerationFailed as error:
            return RenderFailed(FailureReason.NO_IMAGE, str(error), now)
        if image is None and now - render.started >= self.timeout:
            minutes = round(self.timeout / timedelta(minutes=1))
            return RenderFailed(FailureReason.TIMED_OUT, f"no image after {minutes} minutes", now)
        return image


@dataclass(frozen=True)
class GetOutfitImage:
    images: ImageStore

    def __call__(self, key: OutfitKey) -> Image | None:
        return self.images.get(key)
