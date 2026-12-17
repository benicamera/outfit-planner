from collections.abc import Iterable
from dataclasses import dataclass, field, replace

import pytest

from outfit_planner.application.curate_day import CurateDay
from outfit_planner.application.images import GetOutfitImage
from outfit_planner.application.ports import Image
from outfit_planner.application.render_day_images import RenderDayImages
from outfit_planner.application.reroll_day import RerollDay
from outfit_planner.application.wardrobe import AddItem, RetireItem, ReviseItem
from outfit_planner.application.wear import ChooseOutfit, RecordWornOutfit
from outfit_planner.domain.wardrobe import ClothingItem
from tests.builders import appointment, basic_wardrobe, weather
from tests.fakes import (
    FakeAppointments,
    FakeImageGenerator,
    FakeWeather,
    InMemoryImageStore,
    InMemoryPhotoStore,
    InMemorySuggestions,
    InMemoryWardrobe,
    RecordingCurator,
)

FORECAST = weather(9, 15, rain_pct=20)
MEETING = appointment("Team meeting")


def photo_of(item_id: str) -> Image:
    return Image(data=f"photo of {item_id}".encode(), media_type="image/jpeg")


@dataclass
class World:
    """The fakes, and the use cases wired to them as the composition root would."""

    wardrobe: InMemoryWardrobe = field(default_factory=InMemoryWardrobe)
    suggestions: InMemorySuggestions = field(default_factory=InMemorySuggestions)
    weather: FakeWeather = field(default_factory=lambda: FakeWeather(FORECAST))
    appointments: FakeAppointments = field(default_factory=lambda: FakeAppointments([MEETING]))
    curator: RecordingCurator = field(default_factory=RecordingCurator)
    photos: InMemoryPhotoStore = field(default_factory=InMemoryPhotoStore)
    generator: FakeImageGenerator = field(default_factory=FakeImageGenerator)
    images: InMemoryImageStore = field(default_factory=InMemoryImageStore)

    def stock(self, items: Iterable[ClothingItem]) -> None:
        """Adds items to the wardrobe, each with a photo of its own."""
        for item in items:
            self.wardrobe.save(replace(item, photo=self.photos.put(photo_of(item.id))))

    @property
    def curate_day(self) -> CurateDay:
        return CurateDay(
            self.wardrobe, self.suggestions, self.weather, self.appointments, self.curator
        )

    @property
    def reroll_day(self) -> RerollDay:
        return RerollDay(self.wardrobe, self.suggestions, self.curator)

    @property
    def render_day_images(self) -> RenderDayImages:
        return RenderDayImages(
            self.suggestions, self.wardrobe, self.photos, self.generator, self.images
        )

    @property
    def get_outfit_image(self) -> GetOutfitImage:
        return GetOutfitImage(self.images)

    @property
    def choose_outfit(self) -> ChooseOutfit:
        return ChooseOutfit(self.suggestions)

    @property
    def record_worn_outfit(self) -> RecordWornOutfit:
        return RecordWornOutfit(self.suggestions, self.wardrobe)

    @property
    def add_item(self) -> AddItem:
        return AddItem(self.wardrobe, self.photos)

    @property
    def revise_item(self) -> ReviseItem:
        return ReviseItem(self.wardrobe, self.photos)

    @property
    def retire_item(self) -> RetireItem:
        return RetireItem(self.wardrobe)


@pytest.fixture
def world() -> World:
    """A wardrobe of twelve casual outfits, a mild forecast and one meeting."""
    w = World()
    w.stock(basic_wardrobe())
    return w
