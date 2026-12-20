"""In-memory implementations of every outbound port."""

from __future__ import annotations

import hashlib
from collections.abc import Collection, Iterable, Sequence
from dataclasses import dataclass, field
from datetime import UTC, date, datetime

from outfit_planner.application.ports import (
    Charge,
    Image,
    ImageGenerationFailed,
    ImageModerated,
    PhotoUnavailable,
    RenderJob,
    RenderState,
    SourceUnavailable,
    Submission,
)
from outfit_planner.domain.context import Appointment, CurationContext, DailyWeather
from outfit_planner.domain.errors import ItemNotFound
from outfit_planner.domain.outfit import OutfitKey
from outfit_planner.domain.suggestion import Candidate, DailySuggestion
from outfit_planner.domain.wardrobe import ClothingItem, DressCode, ItemId, PhotoRef


class InMemoryWardrobe:
    def __init__(self, items: Iterable[ClothingItem] = ()) -> None:
        self.items = {item.id: item for item in items}

    def active_items(self) -> list[ClothingItem]:
        return [item for item in self.items.values() if not item.retired]

    def retired_items(self) -> list[ClothingItem]:
        return [item for item in self.items.values() if item.retired]

    def get_many(self, ids: Collection[ItemId]) -> list[ClothingItem]:
        missing = [item_id for item_id in ids if item_id not in self.items]
        if missing:
            raise ItemNotFound(", ".join(missing))
        return [self.items[item_id] for item_id in ids]

    def save(self, item: ClothingItem) -> None:
        self.items[item.id] = item


class InMemorySuggestions:
    def __init__(self) -> None:
        self.days: dict[date, DailySuggestion] = {}

    def get(self, day: date) -> DailySuggestion | None:
        return self.days.get(day)

    def history_before(self, day: date) -> list[DailySuggestion]:
        return [self.days[d] for d in sorted(self.days) if d < day]

    def save(self, suggestion: DailySuggestion) -> None:
        self.days[suggestion.day] = suggestion


@dataclass
class StaticWeather:
    weather: DailyWeather | None
    calls: int = 0

    def forecast(self, day: date) -> DailyWeather:
        self.calls += 1
        if self.weather is None:
            raise SourceUnavailable("weather")
        return self.weather


@dataclass
class StaticAppointments:
    appointments: list[Appointment] | None = field(default_factory=list[Appointment])

    def appointments_on(self, day: date) -> list[Appointment]:
        if self.appointments is None:
            raise SourceUnavailable("calendar")
        return self.appointments


@dataclass
class ScriptedCurator:
    """Proposes a fixed list of candidates and records the contexts it was given."""

    proposals: list[Candidate]
    seen: list[CurationContext] = field(default_factory=list[CurationContext])

    def candidates(self, ctx: CurationContext) -> Iterable[Candidate]:
        self.seen.append(ctx)
        return list(self.proposals)


@dataclass
class FakeImageGenerator:
    """Starts a job per outfit, billed `cost` credits, and finishes it after `checks_needed`
    checks. Outfits in `failing` fail when checked, outfits in `moderated` are moderated when
    checked, and outfits in `refused` fail to start."""

    failing: set[frozenset[ItemId]] = field(default_factory=set[frozenset[ItemId]])
    moderated: set[frozenset[ItemId]] = field(default_factory=set[frozenset[ItemId]])
    refused: set[frozenset[ItemId]] = field(default_factory=set[frozenset[ItemId]])
    checks_needed: int = 1
    cost: float | None = 10.0
    received: list[list[tuple[ItemId, Image]]] = field(
        default_factory=list[list[tuple[ItemId, Image]]]
    )
    scenes: list[tuple[DressCode | None, Image | None]] = field(
        default_factory=list[tuple[DressCode | None, Image | None]]
    )
    checks: dict[RenderJob, int] = field(default_factory=dict[RenderJob, int])

    def start(
        self,
        items: Sequence[tuple[ClothingItem, Image]],
        occasion: DressCode | None = None,
        person: Image | None = None,
    ) -> Submission:
        ids = frozenset(item.id for item, _ in items)
        if ids in self.refused:
            raise ImageGenerationFailed("model refused")
        self.received.append([(item.id, photo) for item, photo in items])
        self.scenes.append((occasion, person))
        return Submission(
            RenderJob(f"job-{len(self.received)}:" + "+".join(sorted(ids))), self.cost
        )

    def check(self, job: RenderJob) -> Image | None:
        self.checks[job] = self.checks.get(job, 0) + 1
        ids = job.split(":", 1)[1]
        outfit = frozenset(ItemId(i) for i in ids.split("+"))
        if outfit in self.moderated:
            raise ImageModerated("content moderated")
        if outfit in self.failing:
            raise ImageGenerationFailed("model unavailable")
        if self.checks[job] < self.checks_needed:
            return None
        return Image(ids.encode(), "image/png")


class InMemoryRenders:
    def __init__(self) -> None:
        self.states: dict[OutfitKey, RenderState] = {}

    def all(self) -> dict[OutfitKey, RenderState]:
        return dict(self.states)

    def put(self, key: OutfitKey, state: RenderState) -> None:
        self.states[key] = state

    def remove(self, key: OutfitKey) -> None:
        self.states.pop(key, None)


class InMemoryCosts:
    def __init__(self) -> None:
        self.charges: list[Charge] = []

    def charges_on(self, day: date) -> list[Charge]:
        return [charge for charge in self.charges if charge.day == day]

    def add(self, charge: Charge) -> None:
        self.charges.append(charge)


class InMemoryImageStore:
    def __init__(self) -> None:
        self.images: dict[OutfitKey, Image] = {}

    def get(self, key: OutfitKey) -> Image | None:
        return self.images.get(key)

    def put(self, key: OutfitKey, image: Image) -> None:
        self.images[key] = image


class InMemoryPhotoStore:
    def __init__(self) -> None:
        self.photos: dict[PhotoRef, Image] = {}

    def put(self, photo: Image) -> PhotoRef:
        ref = PhotoRef(hashlib.sha256(photo.data).hexdigest())
        self.photos[ref] = photo
        return ref

    def get(self, ref: PhotoRef) -> Image:
        if ref not in self.photos:
            raise PhotoUnavailable(ref)
        return self.photos[ref]


class InMemoryUserPhoto:
    def __init__(self, photo: Image | None = None) -> None:
        self.photo: tuple[PhotoRef, Image] | None = None
        if photo is not None:
            self.put(photo)

    def get(self) -> tuple[PhotoRef, Image] | None:
        return self.photo

    def put(self, photo: Image) -> PhotoRef:
        ref = PhotoRef(hashlib.sha256(photo.data).hexdigest())
        self.photo = (ref, photo)
        return ref


@dataclass
class FixedClock:
    """Stands still until a test moves `moment`."""

    day: date
    moment: datetime = datetime(2026, 12, 17, 6, 30, tzinfo=UTC)

    def today(self) -> date:
        return self.day

    def now(self) -> datetime:
        return self.moment
