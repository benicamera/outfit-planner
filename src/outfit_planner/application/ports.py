from __future__ import annotations

from collections.abc import Collection, Iterable, Sequence
from dataclasses import dataclass
from datetime import date, datetime
from enum import Enum
from typing import NewType, Protocol

from outfit_planner.domain.context import Appointment, CurationContext, DailyWeather
from outfit_planner.domain.outfit import OutfitKey
from outfit_planner.domain.suggestion import Candidate, DailySuggestion
from outfit_planner.domain.wardrobe import ClothingItem, DressCode, ItemId, PhotoRef


@dataclass(frozen=True)
class Image:
    """A photo or a generated image."""

    data: bytes
    media_type: str


class SourceUnavailable(Exception):
    """A weather or appointment source could not answer."""


class ImageGenerationFailed(Exception):
    pass


class ApiKeyRefused(ImageGenerationFailed):
    """The image service refused the API key."""


class ImageModerated(ImageGenerationFailed):
    """The generator refused the outfit or its image as unsafe. Asking again gets the same
    answer, so it is not tried again."""


class PhotoUnavailable(Exception):
    """A stored photo is gone or cannot be read."""


class WardrobeRepository(Protocol):
    def active_items(self) -> list[ClothingItem]: ...

    def retired_items(self) -> list[ClothingItem]: ...

    def get_many(self, ids: Collection[ItemId]) -> list[ClothingItem]:
        """Items in the order asked, retired ones included. Raises `ItemNotFound`."""
        ...

    def save(self, item: ClothingItem) -> None: ...


class SuggestionRepository(Protocol):
    def get(self, day: date) -> DailySuggestion | None: ...

    def history_before(self, day: date) -> list[DailySuggestion]:
        """Every saved day before `day`, oldest first."""
        ...

    def save(self, suggestion: DailySuggestion) -> None:
        """Upserts by day."""
        ...


class WeatherProvider(Protocol):
    def forecast(self, day: date) -> DailyWeather:
        """Raises `SourceUnavailable`."""
        ...


@dataclass(frozen=True)
class Place:
    """A place a search found: its name, the region and country it is in (either may be
    empty), and where it is."""

    name: str
    region: str
    country: str
    latitude: float
    longitude: float
    timezone: str
    """An IANA name such as Europe/Berlin."""


class PlaceFinder(Protocol):
    def find(self, name: str) -> list[Place]:
        """The places called `name`, best match first; empty when there is none. Raises
        `SourceUnavailable`."""
        ...


class AppointmentSource(Protocol):
    def appointments_on(self, day: date) -> list[Appointment]:
        """Raises `SourceUnavailable`."""
        ...


class OutfitCurator(Protocol):
    def candidates(self, ctx: CurationContext) -> Iterable[Candidate]:
        """Candidate outfits, best first. The domain decides which are valid."""
        ...


RenderJob = NewType("RenderJob", str)
"""A started image render, as the generator names it. Opaque outside the generator."""


@dataclass(frozen=True)
class Submission:
    """A render the generator accepted: its job, and what the generator bills for it in its
    own credits (None when it does not say)."""

    job: RenderJob
    credits: float | None


class OutfitImageGenerator(Protocol):
    """Renders an outfit in two steps, so nothing waits while the model works: `start`
    submits and returns at once, and `check` asks once whether the image is ready."""

    def start(
        self,
        items: Sequence[tuple[ClothingItem, Image]],
        occasion: DressCode | None = None,
        person: Image | None = None,
    ) -> Submission:
        """Starts rendering the outfit from its items and their photos, worn by the person in
        `person` when there is a photo of them, in a scene that suits `occasion` (the dress
        code the day's appointments ask for; `None` when there are none). Raises
        `ImageGenerationFailed`."""
        ...

    def check(self, job: RenderJob) -> Image | None:
        """The image once it is ready, None while it is still being rendered. Raises
        `ImageModerated` when the job was refused as unsafe, and `ImageGenerationFailed` when
        it ended without an image for another reason."""
        ...


@dataclass(frozen=True)
class Rendering:
    """A render under way: the generator's job, when it was started, and how many times the
    outfit has been tried, this one included."""

    job: RenderJob
    started: datetime
    attempts: int = 1


class FailureReason(Enum):
    """Why the last render of an outfit ended without an image."""

    PHOTO_UNAVAILABLE = "photo_unavailable"
    """A photo of one of its items is gone or cannot be read, so it was not started."""
    NOT_STARTED = "not_started"
    """The image generator refused to start it."""
    NO_IMAGE = "no_image"
    """The image generator ended it without an image."""
    TIMED_OUT = "timed_out"
    """It was still not done when the render timeout ran out."""
    MODERATED = "moderated"
    """The image generator refused it as unsafe, so it is never started again."""
    OVER_BUDGET = "over_budget"
    """It was not started because today's renders have spent the daily budget."""


@dataclass(frozen=True)
class RenderFailed:
    """The last render of an outfit ended without an image: why, the details, when, and how
    many times the outfit has been tried (a render kept back by the budget is no try)."""

    reason: FailureReason
    detail: str
    at: datetime
    attempts: int = 1


RenderState = Rendering | RenderFailed


class Renders(Protocol):
    """The renders of images not stored yet, by image key: the one under way, or how the
    last one failed. A key with neither has no render."""

    def all(self) -> dict[OutfitKey, RenderState]: ...

    def put(self, key: OutfitKey, state: RenderState) -> None: ...

    def remove(self, key: OutfitKey) -> None: ...


@dataclass(frozen=True)
class Charge:
    """What one started render cost: the user's date and the moment it started, the outfit's
    image key, and the credits the generator billed (None when it did not say)."""

    day: date
    at: datetime
    key: OutfitKey
    credits: float | None


class CostLedger(Protocol):
    """Every render the image generator accepted, with its cost, kept for good."""

    def charges_on(self, day: date) -> list[Charge]: ...

    def add(self, charge: Charge) -> None: ...


class ImageStore(Protocol):
    def get(self, key: OutfitKey) -> Image | None: ...

    def put(self, key: OutfitKey, image: Image) -> None: ...


class ItemPhotoStore(Protocol):
    def put(self, photo: Image) -> PhotoRef:
        """Stores the photo under the hash of its bytes and returns that reference."""
        ...

    def get(self, ref: PhotoRef) -> Image:
        """Raises `PhotoUnavailable` when the photo is gone or cannot be read."""
        ...


class UserPhotoStore(Protocol):
    """The one photo of the user, which outfit images show wearing the outfit."""

    def get(self) -> tuple[PhotoRef, Image] | None:
        """The photo and the hash of its bytes, or None when the user has set none."""
        ...

    def put(self, photo: Image) -> PhotoRef:
        """Replaces the photo and returns the hash of its bytes."""
        ...


class Clock(Protocol):
    def today(self) -> date:
        """Today in the user's time zone."""
        ...

    def now(self) -> datetime:
        """The current moment, with its time zone."""
        ...
