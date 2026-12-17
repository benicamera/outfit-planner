from __future__ import annotations

from collections.abc import Collection, Iterable, Sequence
from dataclasses import dataclass
from datetime import date
from typing import Protocol

from outfit_planner.domain.context import Appointment, CurationContext, DailyWeather
from outfit_planner.domain.outfit import OutfitKey
from outfit_planner.domain.suggestion import Candidate, DailySuggestion
from outfit_planner.domain.wardrobe import ClothingItem, ItemId, PhotoRef


@dataclass(frozen=True)
class Image:
    """A photo or a generated image."""

    data: bytes
    media_type: str


class SourceUnavailable(Exception):
    """A weather or appointment source could not answer."""


class ImageGenerationFailed(Exception):
    pass


class WardrobeRepository(Protocol):
    def active_items(self) -> list[ClothingItem]: ...

    def get_many(self, ids: Collection[ItemId]) -> list[ClothingItem]:
        """Items in the order asked, retired ones included. Raises `ItemNotFound`."""
        ...

    def save(self, item: ClothingItem) -> None: ...


class SuggestionRepository(Protocol):
    def get(self, day: date) -> DailySuggestion | None: ...

    def recent_before(self, day: date, days: int) -> list[DailySuggestion]:
        """The saved days in the `days` days before `day`, oldest first."""
        ...

    def save(self, suggestion: DailySuggestion) -> None:
        """Upserts by day."""
        ...


class WeatherProvider(Protocol):
    def forecast(self, day: date) -> DailyWeather:
        """Raises `SourceUnavailable`."""
        ...


class AppointmentSource(Protocol):
    def appointments_on(self, day: date) -> list[Appointment]:
        """Raises `SourceUnavailable`."""
        ...


class OutfitCurator(Protocol):
    def candidates(self, ctx: CurationContext) -> Iterable[Candidate]:
        """Candidate outfits, best first. The domain decides which are valid."""
        ...


class OutfitImageGenerator(Protocol):
    def generate(self, items: Sequence[tuple[ClothingItem, Image]]) -> Image:
        """Renders the outfit from its items and their photos. Raises `ImageGenerationFailed`."""
        ...


class ImageStore(Protocol):
    def get(self, key: OutfitKey) -> Image | None: ...

    def put(self, key: OutfitKey, image: Image) -> None: ...


class ItemPhotoStore(Protocol):
    def put(self, photo: Image) -> PhotoRef:
        """Stores the photo under the hash of its bytes and returns that reference."""
        ...

    def get(self, ref: PhotoRef) -> Image: ...


class Clock(Protocol):
    def today(self) -> date:
        """Today in the user's time zone."""
        ...
