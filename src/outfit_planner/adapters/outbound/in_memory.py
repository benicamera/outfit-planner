"""In-memory adapters, for tests and local development."""

from __future__ import annotations

from collections.abc import Iterable, Mapping, Sequence
from datetime import date

from outfit_planner.domain.appointments import Appointment
from outfit_planner.domain.curation.context import CurationContext
from outfit_planner.domain.history import ChosenOutfit
from outfit_planner.domain.outfit import Outfit
from outfit_planner.domain.suggestions import DailySuggestions, OutfitImage
from outfit_planner.domain.wardrobe import ClothingItem, ItemId
from outfit_planner.domain.weather import DailyWeather


class InMemoryWardrobe:
    def __init__(self, items: Iterable[ClothingItem] = ()) -> None:
        self._items = {item.id: item for item in items}

    def list_items(self) -> Sequence[ClothingItem]:
        return list(self._items.values())

    def get(self, item_id: ItemId) -> ClothingItem | None:
        return self._items.get(item_id)

    def save(self, item: ClothingItem) -> None:
        self._items[item.id] = item

    def remove(self, item_id: ItemId) -> None:
        self._items.pop(item_id, None)


class InMemoryOutfitHistory:
    def __init__(self, chosen: Iterable[ChosenOutfit] = ()) -> None:
        self._by_day = {c.day: c for c in chosen}

    def list_chosen(self, before: date) -> Sequence[ChosenOutfit]:
        return [c for day, c in sorted(self._by_day.items()) if day < before]

    def record(self, chosen: ChosenOutfit) -> None:
        self._by_day[chosen.day] = chosen


class InMemorySuggestions:
    def __init__(self) -> None:
        self._by_day: dict[date, DailySuggestions] = {}

    def get(self, day: date) -> DailySuggestions | None:
        return self._by_day.get(day)

    def save(self, suggestions: DailySuggestions) -> None:
        self._by_day[suggestions.day] = suggestions


class FixedWeather:
    """Returns preset weather per day, or one default for every day."""

    def __init__(
        self, default: DailyWeather | None = None, by_day: Mapping[date, DailyWeather] | None = None
    ) -> None:
        self._default = default
        self._by_day = dict(by_day or {})

    def forecast_for(self, day: date) -> DailyWeather:
        if day in self._by_day:
            return self._by_day[day]
        if self._default is None:
            raise LookupError(f"no weather configured for {day}")
        return DailyWeather(
            day=day,
            min_temp_c=self._default.min_temp_c,
            max_temp_c=self._default.max_temp_c,
            precipitation_probability=self._default.precipitation_probability,
            wind_speed_kph=self._default.wind_speed_kph,
        )


class InMemoryAppointments:
    def __init__(self, appointments: Iterable[Appointment] = ()) -> None:
        self._appointments = list(appointments)

    def appointments_on(self, day: date) -> Sequence[Appointment]:
        return [a for a in self._appointments if a.start.date() <= day <= a.end.date()]

    def add(self, appointment: Appointment) -> None:
        self._appointments.append(appointment)


class PlaceholderImageGenerator:
    """Pretends to render: returns a deterministic URI per outfit."""

    def generate(self, outfit: Outfit, context: CurationContext) -> OutfitImage:
        return OutfitImage(uri=f"placeholder://{context.day.isoformat()}/{outfit.key}")


class FixedClock:
    def __init__(self, today: date) -> None:
        self._today = today

    def today(self) -> date:
        return self._today

    def set(self, today: date) -> None:
        self._today = today
