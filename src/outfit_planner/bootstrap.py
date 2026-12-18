"""The composition root: the one place that builds adapters and wires them into use cases."""

from __future__ import annotations

from dataclasses import dataclass
from pathlib import Path

from outfit_planner.adapters.outbound.calendar.unavailable import NoCalendar
from outfit_planner.adapters.outbound.clock import SystemClock
from outfit_planner.adapters.outbound.persistence.json_files import JsonSuggestions, JsonWardrobe
from outfit_planner.adapters.outbound.storage.files import FilePhotoStore, FileUserPhoto
from outfit_planner.adapters.outbound.weather.open_meteo import NoWeather, OpenMeteoWeather
from outfit_planner.application.curate_day import CurateDay
from outfit_planner.application.ports import (
    Clock,
    SuggestionRepository,
    WardrobeRepository,
    WeatherProvider,
)
from outfit_planner.application.reroll_day import RerollDay
from outfit_planner.application.wardrobe import AddItem, RetireItem, SetUserPhoto, WashItem
from outfit_planner.application.wear import ChooseOutfit, RecordWornOutfit
from outfit_planner.config import Settings, load_settings
from outfit_planner.domain.curation import RuleBasedCurator


@dataclass(frozen=True)
class App:
    """The use cases an inbound adapter calls, and the ports it reads to show their results."""

    curate_day: CurateDay
    reroll_day: RerollDay
    choose_outfit: ChooseOutfit
    record_worn_outfit: RecordWornOutfit
    add_item: AddItem
    retire_item: RetireItem
    wash_item: WashItem
    set_user_photo: SetUserPhoto
    wardrobe: WardrobeRepository
    suggestions: SuggestionRepository
    weather: WeatherProvider
    clock: Clock


def build_app(data_dir: Path) -> App:
    """Wires the app over a data folder: `settings.json`, `wardrobe.json`, `days/`, `photos/`
    and `user/` (the photo of the user that outfit images show)."""
    settings_file = data_dir / "settings.json"
    settings = load_settings(settings_file) if settings_file.exists() else Settings()
    location = settings.location
    wardrobe = JsonWardrobe(data_dir / "wardrobe.json")
    suggestions = JsonSuggestions(data_dir / "days")
    photos = FilePhotoStore(data_dir / "photos")
    weather: WeatherProvider = (
        NoWeather()
        if location is None
        else OpenMeteoWeather(location.latitude, location.longitude, location.timezone)
    )
    curator = RuleBasedCurator(settings.curation)
    return App(
        curate_day=CurateDay(wardrobe, suggestions, weather, NoCalendar(), curator),
        reroll_day=RerollDay(wardrobe, suggestions, curator),
        choose_outfit=ChooseOutfit(suggestions),
        record_worn_outfit=RecordWornOutfit(suggestions, wardrobe),
        add_item=AddItem(wardrobe, photos),
        retire_item=RetireItem(wardrobe),
        wash_item=WashItem(wardrobe),
        set_user_photo=SetUserPhoto(FileUserPhoto(data_dir / "user")),
        wardrobe=wardrobe,
        suggestions=suggestions,
        weather=weather,
        clock=SystemClock(None if location is None else location.timezone),
    )
