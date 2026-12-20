"""The composition root: the one place that builds adapters and wires them into use cases."""

from __future__ import annotations

import os
from dataclasses import dataclass
from datetime import timedelta
from enum import Enum
from pathlib import Path
from zoneinfo import ZoneInfo

from outfit_planner.adapters.outbound.calendar.ics_feed import IcsCalendar
from outfit_planner.adapters.outbound.calendar.unavailable import NoCalendar
from outfit_planner.adapters.outbound.clock import SystemClock
from outfit_planner.adapters.outbound.imaging.bfl_flux import BflFluxImageGenerator, BflSettings
from outfit_planner.adapters.outbound.imaging.unavailable import NoImageGenerator
from outfit_planner.adapters.outbound.persistence.json_files import (
    JsonCosts,
    JsonRenders,
    JsonSuggestions,
    JsonWardrobe,
)
from outfit_planner.adapters.outbound.storage.files import (
    FileImageStore,
    FilePhotoStore,
    FileUserPhoto,
    write_atomically,
)
from outfit_planner.adapters.outbound.weather.open_meteo import (
    PLACES_URL,
    NoWeather,
    OpenMeteoPlaces,
    OpenMeteoWeather,
)
from outfit_planner.application.curate_day import CurateDay
from outfit_planner.application.day_view import GetDaySupply, GetDayView
from outfit_planner.application.history import GetHistory
from outfit_planner.application.ports import (
    AppointmentSource,
    Clock,
    ItemPhotoStore,
    OutfitImageGenerator,
    PlaceFinder,
    Renders,
    SuggestionRepository,
    WardrobeRepository,
    WeatherProvider,
)
from outfit_planner.application.render_day_images import (
    CollectImages,
    GetOutfitImage,
    PlanDayRenders,
    RenderDayImages,
)
from outfit_planner.application.reroll_day import RerollDay, UndoReroll
from outfit_planner.application.wardrobe import (
    AddItem,
    GetWardrobeView,
    RetireItem,
    ReviseItem,
    SetUserPhoto,
    UnretireItem,
    WashItem,
)
from outfit_planner.application.wear import ChooseOutfit, RecordWornOutfit, UndoChoice
from outfit_planner.config import Location, Settings, load_settings
from outfit_planner.domain.curation import RuleBasedCurator
from outfit_planner.domain.errors import InvalidSettings

API_KEY_VARIABLE = "BFL_API_KEY"
API_KEY_FILE = "bfl_api_key"
CALENDAR_URL_VARIABLE = "OUTFIT_PLANNER_CALENDAR_URL"
CALENDAR_URL_FILE = "calendar_url"
PLACES_URL_VARIABLE = "OUTFIT_PLANNER_GEOCODING_URL"
"""Sends the city search to another Open-Meteo geocoding server, such as a local stand-in."""


@dataclass(frozen=True)
class Secret:
    """Where a secret lives: an environment variable, which wins, or a file in the data folder."""

    variable: str
    filename: str


BFL_API_KEY = Secret(API_KEY_VARIABLE, API_KEY_FILE)
CALENDAR_URL = Secret(CALENDAR_URL_VARIABLE, CALENDAR_URL_FILE)


class SecretState(Enum):
    NOT_SET = "not set"
    IN_FILE = "saved in the data folder"
    IN_ENVIRONMENT = "set by the environment"


@dataclass(frozen=True)
class App:
    """The use cases an inbound adapter calls, and the ports it reads to show their results."""

    curate_day: CurateDay
    reroll_day: RerollDay
    undo_reroll: UndoReroll
    choose_outfit: ChooseOutfit
    undo_choice: UndoChoice
    record_worn_outfit: RecordWornOutfit
    add_item: AddItem
    revise_item: ReviseItem
    retire_item: RetireItem
    unretire_item: UnretireItem
    wash_item: WashItem
    set_user_photo: SetUserPhoto
    plan_day_renders: PlanDayRenders
    render_day_images: RenderDayImages
    collect_images: CollectImages
    outfit_image: GetOutfitImage
    day_view: GetDayView
    day_supply: GetDaySupply
    history: GetHistory
    wardrobe_view: GetWardrobeView
    images: FileImageStore
    photos: ItemPhotoStore
    renders_images: bool
    """False when there is no image generator (no API key), so images stay placeholders."""
    renders: Renders
    wardrobe: WardrobeRepository
    suggestions: SuggestionRepository
    weather: WeatherProvider
    places: PlaceFinder
    clock: Clock


def build_app(data_dir: Path) -> App:
    """Wires the app over a data folder: `settings.json`, `wardrobe.json`, `days/`, `photos/`,
    `user/` (the photo of the user that outfit images show), `images/` (the generated
    images), `renders.json` (the renders under way and the ones that failed), `costs.json`
    (what each started render cost) and, optionally, the secrets `bfl_api_key` and
    `calendar_url`."""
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
    user_photo = FileUserPhoto(data_dir / "user")
    images = FileImageStore(data_dir / "images")
    renders = JsonRenders(data_dir / "renders.json")
    clock = SystemClock(None if location is None else location.timezone)
    generator = _image_generator(data_dir, settings)
    calendar = _calendar(data_dir, location)
    plan = PlanDayRenders(
        wardrobe,
        suggestions,
        user_photo,
        settings.curation,
        scene_from_appointments=settings.imaging.scene_from_appointments,
    )
    supply = GetDaySupply(wardrobe, suggestions)
    return App(
        curate_day=CurateDay(wardrobe, suggestions, weather, calendar, curator, clock),
        reroll_day=RerollDay(wardrobe, suggestions, curator, clock),
        undo_reroll=UndoReroll(suggestions),
        choose_outfit=ChooseOutfit(suggestions),
        undo_choice=UndoChoice(suggestions),
        record_worn_outfit=RecordWornOutfit(suggestions, wardrobe),
        add_item=AddItem(wardrobe, photos),
        revise_item=ReviseItem(wardrobe, photos),
        retire_item=RetireItem(wardrobe),
        unretire_item=UnretireItem(wardrobe),
        wash_item=WashItem(wardrobe),
        set_user_photo=SetUserPhoto(user_photo),
        plan_day_renders=plan,
        render_day_images=RenderDayImages(
            plan,
            photos,
            generator,
            images,
            renders,
            clock,
            JsonCosts(data_dir / "costs.json"),
            daily_budget=settings.imaging.daily_budget_credits,
        ),
        collect_images=CollectImages(
            generator,
            images,
            renders,
            clock,
            timeout=timedelta(minutes=settings.imaging.render_timeout_min),
        ),
        outfit_image=GetOutfitImage(images),
        day_view=GetDayView(plan, supply, suggestions, wardrobe, images, renders),
        day_supply=supply,
        history=GetHistory(suggestions, wardrobe),
        wardrobe_view=GetWardrobeView(wardrobe, suggestions),
        images=images,
        photos=photos,
        renders_images=not isinstance(generator, NoImageGenerator),
        renders=renders,
        wardrobe=wardrobe,
        suggestions=suggestions,
        weather=weather,
        places=OpenMeteoPlaces(os.environ.get(PLACES_URL_VARIABLE) or PLACES_URL),
        clock=clock,
    )


def _image_generator(data_dir: Path, settings: Settings) -> OutfitImageGenerator:
    key = read_secret(data_dir, BFL_API_KEY)
    if not key:
        key_file = data_dir / API_KEY_FILE
        return NoImageGenerator(f"no BFL API key: set {API_KEY_VARIABLE} or write it to {key_file}")
    return BflFluxImageGenerator(key, settings.imaging)


def _calendar(data_dir: Path, location: Location | None) -> AppointmentSource:
    """The ICS feed in the user's time zone, or the machine's local time without a location."""
    url = read_secret(data_dir, CALENDAR_URL)
    if not url:
        return NoCalendar()
    return IcsCalendar(url, None if location is None else ZoneInfo(location.timezone))


def read_secret(data_dir: Path, secret: Secret) -> str:
    """A secret from the environment or, for scheduled runs that do not see the shell's
    environment, from its file in the data folder. Empty when neither has it."""
    value = os.environ.get(secret.variable, "").strip()
    path = data_dir / secret.filename
    if not value and path.is_file():
        try:
            value = path.read_text(encoding="utf-8").strip()
        except (OSError, UnicodeDecodeError) as error:
            raise InvalidSettings(f"cannot read {path}: {error}") from error
    return value


def secret_state(data_dir: Path, secret: Secret) -> SecretState:
    """Where the secret comes from, without reading it out."""
    if os.environ.get(secret.variable, "").strip():
        return SecretState.IN_ENVIRONMENT
    return SecretState.IN_FILE if read_secret(data_dir, secret) else SecretState.NOT_SET


def store_secret(data_dir: Path, secret: Secret, value: str | None) -> None:
    """Saves the secret to its file, written whole and readable by the user only, or removes
    the file for None."""
    path = data_dir / secret.filename
    if value is None:
        path.unlink(missing_ok=True)
        return
    write_atomically(path, (value.strip() + "\n").encode())


def check_calendar_url(url: str) -> None:
    """Raises `InvalidSettings`, without naming the URL, when the feed would not start."""
    IcsCalendar(url, None)


def bfl_credits(key: str, settings: BflSettings) -> float:
    """The credit balance BFL reports for the key, which shows whether BFL takes it. Raises
    `ApiKeyRefused` or, when BFL cannot answer, `ImageGenerationFailed`."""
    return BflFluxImageGenerator(key, settings).credits()
