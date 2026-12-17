"""In-memory implementations of every port."""

import hashlib
from collections.abc import Iterable, Mapping, Sequence
from datetime import date, timedelta
from typing import TYPE_CHECKING

from outfit_planner.application.ports import (
    AppointmentSource,
    Clock,
    Image,
    ImageGenerationFailed,
    ImageStore,
    ItemPhotoStore,
    OutfitCurator,
    OutfitImageGenerator,
    SourceUnavailable,
    SuggestionRepository,
    WardrobeRepository,
    WeatherProvider,
)
from outfit_planner.domain.context import Appointment, CurationContext, DailyWeather
from outfit_planner.domain.curation import RuleBasedCurator
from outfit_planner.domain.outfit import Outfit, OutfitKey
from outfit_planner.domain.suggestion import DailySuggestion
from outfit_planner.domain.wardrobe import ClothingItem, ItemId, PhotoRef


class InMemoryWardrobe:
    def __init__(self, items: Iterable[ClothingItem] = ()) -> None:
        self._items = {item.id: item for item in items}

    def list_active(self) -> Sequence[ClothingItem]:
        return [item for item in self._items.values() if not item.retired]

    def get_many(self, ids: Iterable[ItemId]) -> Mapping[ItemId, ClothingItem]:
        return {i: self._items[i] for i in ids if i in self._items}

    def save(self, item: ClothingItem) -> None:
        self._items[item.id] = item


class InMemorySuggestions:
    def __init__(self, suggestions: Iterable[DailySuggestion] = ()) -> None:
        self._days = {s.day: s for s in suggestions}

    def get(self, day: date) -> DailySuggestion | None:
        return self._days.get(day)

    def recent(self, before: date, days: int) -> Sequence[DailySuggestion]:
        since = before - timedelta(days=days)
        found = [s for s in self._days.values() if since <= s.day < before]
        return sorted(found, key=lambda s: s.day, reverse=True)

    def save(self, suggestion: DailySuggestion) -> None:
        self._days[suggestion.day] = suggestion


class FakeWeather:
    """Answers with `weather`, or raises SourceUnavailable while `available` is False."""

    def __init__(self, weather: DailyWeather, *, available: bool = True) -> None:
        self.weather = weather
        self.available = available
        self.requested: list[date] = []

    def forecast(self, day: date) -> DailyWeather:
        self.requested.append(day)
        if not self.available:
            raise SourceUnavailable("weather service down")
        return self.weather


class FakeAppointments:
    """Answers with `appointments`, or raises SourceUnavailable while `available` is False."""

    def __init__(self, appointments: Sequence[Appointment] = (), *, available: bool = True) -> None:
        self.appointments = appointments
        self.available = available
        self.requested: list[date] = []

    def appointments_on(self, day: date) -> Sequence[Appointment]:
        self.requested.append(day)
        if not self.available:
            raise SourceUnavailable("calendar feed down")
        return self.appointments


class RecordingCurator:
    """Delegates to a curator and records the contexts it was asked about."""

    def __init__(self, inner: RuleBasedCurator | None = None) -> None:
        self._inner = inner or RuleBasedCurator()
        self.contexts: list[CurationContext] = []

    def candidates(self, ctx: CurationContext) -> Iterable[Outfit]:
        self.contexts.append(ctx)
        return self._inner.candidates(ctx)


class FakeImageGenerator:
    """Renders an image naming the items. The next `failures` renders fail."""

    def __init__(self) -> None:
        self.failures = 0
        self.requests: list[Sequence[tuple[ClothingItem, Image]]] = []

    def render(self, items: Sequence[tuple[ClothingItem, Image]]) -> Image:
        self.requests.append(items)
        if self.failures:
            self.failures -= 1
            raise ImageGenerationFailed("model refused")
        names = ",".join(item.id for item, _ in items)
        return Image(data=f"render of {names}".encode(), media_type="image/png")


class InMemoryImageStore:
    def __init__(self) -> None:
        self._images: dict[OutfitKey, Image] = {}

    def get(self, key: OutfitKey) -> Image | None:
        return self._images.get(key)

    def put(self, key: OutfitKey, image: Image) -> None:
        self._images[key] = image


class PhotoStoreDown(Exception):
    pass


class InMemoryPhotoStore:
    """Stores photos by the hash of their bytes, or raises PhotoStoreDown while
    `available` is False."""

    def __init__(self) -> None:
        self.available = True
        self._photos: dict[PhotoRef, Image] = {}

    def put(self, photo: Image) -> PhotoRef:
        if not self.available:
            raise PhotoStoreDown
        ref = PhotoRef(hashlib.sha256(photo.data).hexdigest())
        self._photos[ref] = photo
        return ref

    def get(self, ref: PhotoRef) -> Image:
        return self._photos[ref]


class FixedClock:
    def __init__(self, today: date) -> None:
        self._today = today

    def today(self) -> date:
        return self._today


if TYPE_CHECKING:
    # Pyright checks that each fake, and the rule-based curator, satisfies its port.
    _wardrobe: WardrobeRepository = InMemoryWardrobe()
    _suggestions: SuggestionRepository = InMemorySuggestions()
    _weather: WeatherProvider = FakeWeather(DailyWeather(0, 0, 0, 0, ""))
    _appointments: AppointmentSource = FakeAppointments()
    _curators: tuple[OutfitCurator, ...] = (RuleBasedCurator(), RecordingCurator())
    _generator: OutfitImageGenerator = FakeImageGenerator()
    _images: ImageStore = InMemoryImageStore()
    _photos: ItemPhotoStore = InMemoryPhotoStore()
    _clock: Clock = FixedClock(date(2026, 1, 1))
