from __future__ import annotations

from collections.abc import Collection, Iterable, Sequence
from dataclasses import dataclass
from datetime import date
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


class WardrobeRepository(Protocol):
    def active_items(self) -> list[ClothingItem]: ...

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


class OutfitImageGenerator(Protocol):
    """Renders an outfit in two steps, so nothing waits while the model works: `start`
    submits and returns at once, and `check` asks once whether the image is ready."""

    def start(
        self,
        items: Sequence[tuple[ClothingItem, Image]],
        occasion: DressCode | None = None,
        person: Image | None = None,
    ) -> RenderJob:
        """Starts rendering the outfit from its items and their photos, worn by the person in
        `person` when there is a photo of them, in a scene that suits `occasion` (the dress
        code the day's appointments ask for; `None` when there are none). Raises
        `ImageGenerationFailed`."""
        ...

    def check(self, job: RenderJob) -> Image | None:
        """The image once it is ready, None while it is still being rendered. Raises
        `ImageGenerationFailed` when the job ended without an image, so it must be started
        again."""
        ...


class RenderJobs(Protocol):
    """The renders that were started and not yet collected, by the key of their image."""

    def pending(self) -> dict[OutfitKey, RenderJob]: ...

    def put(self, key: OutfitKey, job: RenderJob) -> None: ...

    def remove(self, key: OutfitKey) -> None: ...


class ImageStore(Protocol):
    def get(self, key: OutfitKey) -> Image | None: ...

    def put(self, key: OutfitKey, image: Image) -> None: ...


class ItemPhotoStore(Protocol):
    def put(self, photo: Image) -> PhotoRef:
        """Stores the photo under the hash of its bytes and returns that reference."""
        ...

    def get(self, ref: PhotoRef) -> Image: ...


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
