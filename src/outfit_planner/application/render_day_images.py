from __future__ import annotations

import logging
from collections.abc import Iterable
from dataclasses import dataclass
from datetime import date, datetime, timedelta

from outfit_planner.application.ports import (
    Charge,
    Clock,
    CostLedger,
    FailureReason,
    Image,
    ImageGenerationFailed,
    ImageModerated,
    ImageStore,
    ItemPhotoStore,
    OutfitImageGenerator,
    PhotoUnavailable,
    RenderFailed,
    Rendering,
    Renders,
    Submission,
    SuggestionRepository,
    UserPhotoStore,
    WardrobeRepository,
)
from outfit_planner.application.wardrobe import item_order
from outfit_planner.domain.curation import DEFAULT_SETTINGS, CurationSettings, required_dress_code
from outfit_planner.domain.errors import DayNotFound
from outfit_planner.domain.outfit import Outfit, OutfitKey, outfit_key
from outfit_planner.domain.wardrobe import ClothingItem, DressCode, PhotoRef

logger = logging.getLogger(__name__)

FAILURES_KEPT = timedelta(days=1)
"""How long a failed render is remembered, so the record of renders stays small. A moderated
one is kept for good."""
MAX_ATTEMPTS = 3
"""How many times an outfit is tried before it is left alone until its failure is forgotten."""


def tried_again(failure: RenderFailed) -> bool:
    """Whether `RenderDayImages` starts a failed outfit again: not once it was moderated, since
    the same request is refused again, nor after `MAX_ATTEMPTS` tries."""
    return failure.reason is not FailureReason.MODERATED and failure.attempts < MAX_ATTEMPTS


@dataclass(frozen=True)
class OutfitRender:
    """One outfit of the day's current round, with what its image shows and the key of it."""

    outfit: Outfit
    items: list[ClothingItem]
    key: OutfitKey


@dataclass(frozen=True)
class DayRenders:
    """The day's scene (its occasion and the user's photo, with the photo's hash) and one
    `OutfitRender` per current outfit. `first_round` is True while the current round is 
    the one the day was curated with."""

    occasion: DressCode | None
    person: Image | None
    person_ref: PhotoRef | None
    outfits: list[OutfitRender]
    first_round: bool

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
        return DayRenders(
            occasion,
            person,
            person_ref,
            outfits,
            first_round=len(suggestion.rounds) == 1,
        )


@dataclass(frozen=True)
class Started:
    """What `RenderDayImages` did: how many renders started, and how the others failed."""

    started: int
    failures: list[RenderFailed]


@dataclass(frozen=True)
class RenderDayImages:
    """Starts rendering each outfit of the day's current round that has no image and no
    render under way. It returns at once; `CollectImages` stores the images later. The first
    tries of a round start together, so the user can swipe through all three pictures: those
    of the day's first round always, those of a new round only while the renders started
    today have not spent `daily_budget` credits. A failed outfit is started again while
    `tried_again` allows and the budget is not spent. An outfit kept back by the budget is
    recorded as over budget and starts when it allows. Each accepted render's cost goes into
    the ledger. An outfit that cannot start is recorded as failed, and the others still
    start."""

    plan: PlanDayRenders
    photos: ItemPhotoStore
    generator: OutfitImageGenerator
    images: ImageStore
    renders: Renders
    clock: Clock
    ledger: CostLedger
    daily_budget: float

    def __call__(self, day: date) -> Started:
        planned = self.plan(day)
        due = self._due(planned.outfits)
        if not due:
            return Started(0, [])
        today = self.clock.today()
        spent = sum(charge.credits or 0 for charge in self.ledger.charges_on(today))
        first_tries_start = planned.first_round or spent < self.daily_budget
        started = 0
        failures: list[RenderFailed] = []
        for render, tries in due:
            now = self.clock.now()
            allowed = first_tries_start if tries == 0 else spent < self.daily_budget
            if not allowed:
                detail = f"today's budget of {self.daily_budget:g} credits is spent"
                outcome = RenderFailed(FailureReason.OVER_BUDGET, detail, now, tries)
            else:
                outcome = self._submit(render, planned, now, tries + 1)
            if isinstance(outcome, Submission):
                self.ledger.add(Charge(today, now, render.key, outcome.credits))
                self.renders.put(render.key, Rendering(outcome.job, now, tries + 1))
                spent += outcome.credits or 0
                started += 1
            else:
                names = ", ".join(
                    item.details.name for item in sorted(render.items, key=item_order)
                )
                logger.warning("rendering %s did not start: %s", names, outcome.detail)
                self.renders.put(render.key, outcome)
                failures.append(outcome)
        return Started(started, failures)

    def _due(self, outfits: list[OutfitRender]) -> list[tuple[OutfitRender, int]]:
        """The outfits to start, each with how many times it was tried before."""
        states = self.renders.all()
        due: list[tuple[OutfitRender, int]] = []
        for render in outfits:
            if self.images.get(render.key) is not None:
                continue
            match states.get(render.key):
                case None:
                    due.append((render, 0))
                case RenderFailed() as failure if tried_again(failure):
                    due.append((render, failure.attempts))
                case _:
                    pass
        return due

    def _submit(
        self, render: OutfitRender, planned: DayRenders, now: datetime, attempt: int
    ) -> Submission | RenderFailed:
        references: list[tuple[ClothingItem, Image]] = []
        for item in render.items:
            try:
                references.append((item, self.photos.get(item.photo)))
            except PhotoUnavailable:
                detail = f"the photo of {item.details.name} cannot be read"
                return RenderFailed(FailureReason.PHOTO_UNAVAILABLE, detail, now, attempt)
        try:
            return self.generator.start(references, planned.occasion, planned.person)
        except ImageGenerationFailed as error:
            return RenderFailed(FailureReason.NOT_STARTED, str(error), now, attempt)


@dataclass(frozen=True)
class Collected:
    stored: int
    failed: int
    pending: int


@dataclass(frozen=True)
class CollectImages:
    """Asks once about every render under way and stores the images that are ready. A render
    that ended without an image, or is still not done after `timeout`, is recorded as failed,
    so the next `RenderDayImages` starts it again if `tried_again` allows. A failure is
    forgotten after `FAILURES_KEPT`, except a moderated one. With nothing under way it asks
    nothing, so a scheduler can run it every minute."""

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
                moderated = state.reason is FailureReason.MODERATED
                if not moderated and now - state.at >= FAILURES_KEPT:
                    self.renders.remove(key)
                continue
            match self._check(state, now):
                case Image() as image:
                    self.images.put(key, image)
                    self.renders.remove(key)
                    stored += 1
                case RenderFailed() as failure:
                    logger.warning("rendering an outfit failed: %s", failure.detail)
                    self.renders.put(key, failure)
                    failed += 1
                case None:
                    pending += 1
        return Collected(stored, failed, pending)

    def _check(self, render: Rendering, now: datetime) -> Image | RenderFailed | None:
        try:
            image = self.generator.check(render.job)
        except ImageModerated as error:
            return RenderFailed(FailureReason.MODERATED, str(error), now, render.attempts)
        except ImageGenerationFailed as error:
            return RenderFailed(FailureReason.NO_IMAGE, str(error), now, render.attempts)
        if image is None and now - render.started >= self.timeout:
            minutes = round(self.timeout / timedelta(minutes=1))
            detail = f"no image after {minutes} minutes"
            return RenderFailed(FailureReason.TIMED_OUT, detail, now, render.attempts)
        return image


@dataclass(frozen=True)
class GetOutfitImage:
    images: ImageStore

    def __call__(self, key: OutfitKey) -> Image | None:
        return self.images.get(key)
