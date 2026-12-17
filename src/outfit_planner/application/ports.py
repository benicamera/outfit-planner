"""The outbound ports the use cases depend on. Adapters implement them."""

from collections.abc import Iterable, Mapping, Sequence
from dataclasses import dataclass
from datetime import date
from typing import Protocol

from outfit_planner.domain.context import Appointment, CurationContext, DailyWeather
from outfit_planner.domain.outfit import Outfit, OutfitKey
from outfit_planner.domain.suggestion import DailySuggestion
from outfit_planner.domain.wardrobe import ClothingItem, ItemId, PhotoRef


@dataclass(frozen=True, slots=True)
class Image:
    """A photo or a generated image."""

    data: bytes
    media_type: str


class SourceUnavailable(Exception):
    """A weather or appointment source could not answer."""


class ImageGenerationFailed(Exception):
    """The image generator could not render an outfit."""


class WardrobeRepository(Protocol):
    def list_active(self) -> Sequence[ClothingItem]: ...

    def get_many(self, ids: Iterable[ItemId]) -> Mapping[ItemId, ClothingItem]:
        """The items found, retired ones included; unknown ids are left out."""
        ...

    def save(self, item: ClothingItem) -> None: ...


class SuggestionRepository(Protocol):
    def get(self, day: date) -> DailySuggestion | None: ...

    def recent(self, before: date, days: int) -> Sequence[DailySuggestion]:
        """The saved days in the `days` days before `before`, most recent first."""
        ...

    def save(self, suggestion: DailySuggestion) -> None:
        """Inserts or replaces the record for the suggestion's day."""
        ...


class WeatherProvider(Protocol):
    def forecast(self, day: date) -> DailyWeather:
        """Raises SourceUnavailable when the forecast cannot be fetched."""
        ...


class AppointmentSource(Protocol):
    def appointments_on(self, day: date) -> Sequence[Appointment]:
        """Raises SourceUnavailable when the appointments cannot be fetched."""
        ...


class OutfitCurator(Protocol):
    def candidates(self, ctx: CurationContext) -> Iterable[Outfit]:
        """Candidate outfits, best first. The domain keeps only valid ones."""
        ...


class OutfitImageGenerator(Protocol):
    def render(self, items: Sequence[tuple[ClothingItem, Image]]) -> Image:
        """An image of the items, each given with its photo.

        Raises ImageGenerationFailed when the image cannot be rendered.
        """
        ...


class ImageStore(Protocol):
    def get(self, key: OutfitKey) -> Image | None: ...

    def put(self, key: OutfitKey, image: Image) -> None: ...


class ItemPhotoStore(Protocol):
    def put(self, photo: Image) -> PhotoRef:
        """Stores the photo and returns the hash of its bytes."""
        ...

    def get(self, ref: PhotoRef) -> Image: ...


class Clock(Protocol):
    def today(self) -> date:
        """Today in the user's time zone."""
        ...
