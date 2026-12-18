from datetime import date

import pytest

from outfit_planner.application.curate_day import CurateDay
from outfit_planner.application.ports import Image
from outfit_planner.application.render_day_images import GetOutfitImage, RenderDayImages
from outfit_planner.domain.context import Appointment
from outfit_planner.domain.errors import DayNotFound
from outfit_planner.domain.outfit import OutfitKey, outfit_key
from outfit_planner.domain.wardrobe import ClothingItem, DressCode, ItemId, PhotoRef
from tests.builders import DAY, appointment, details, ids, wardrobe
from tests.fakes import (
    FakeImageGenerator,
    InMemoryImageStore,
    InMemoryPhotoStore,
    InMemorySuggestions,
    InMemoryUserPhoto,
    InMemoryWardrobe,
    ScriptedCurator,
    StaticAppointments,
    StaticWeather,
)

ME = Image(b"me.jpg", "image/jpeg")

A = ids("tee", "jeans", "sneakers")
B = ids("sweater", "jeans", "boots")
C = ids("dress", "sneakers")


class World:
    def __init__(self, appointments: tuple[Appointment, ...] = ()) -> None:
        self.photos = InMemoryPhotoStore()
        self.wardrobe = InMemoryWardrobe(self._with_stored_photos(wardrobe()))
        self.suggestions = InMemorySuggestions()
        self.generator = FakeImageGenerator()
        self.images = InMemoryImageStore()
        self.user_photo = InMemoryUserPhoto()
        CurateDay(
            self.wardrobe,
            self.suggestions,
            StaticWeather(None),
            StaticAppointments(list(appointments)),
            ScriptedCurator([A, B, C]),
        )(DAY)

    def _with_stored_photos(self, items: list[ClothingItem]) -> list[ClothingItem]:
        return [
            ClothingItem(
                i.id, i.details, self.photos.put(Image(f"{i.id}.jpg".encode(), "image/jpeg"))
            )
            for i in items
        ]

    def render(self, day: date = DAY) -> None:
        RenderDayImages(
            self.wardrobe,
            self.suggestions,
            self.photos,
            self.generator,
            self.images,
            self.user_photo,
        )(day)

    def key(
        self,
        outfit: tuple[ItemId, ...],
        occasion: DressCode | None = None,
        person: PhotoRef | None = None,
    ) -> OutfitKey:
        return outfit_key(self.wardrobe.get_many(outfit), occasion, person)


def test_renders_each_current_outfit_from_its_item_photos() -> None:
    world = World()

    world.render()

    assert set(world.images.images) == {world.key(A), world.key(B), world.key(C)}
    assert world.generator.received[2] == [
        (ItemId("dress"), Image(b"dress.jpg", "image/jpeg")),
        (ItemId("sneakers"), Image(b"sneakers.jpg", "image/jpeg")),
    ]


def test_rendering_again_generates_nothing_new() -> None:
    world = World()
    world.render()

    world.render()

    assert len(world.generator.received) == 3


def test_a_failed_render_is_left_for_the_next_run() -> None:
    world = World()
    world.generator.failing = {frozenset(B)}

    world.render()

    assert set(world.images.images) == {world.key(A), world.key(C)}

    world.generator.failing = set()
    world.render()

    assert world.key(B) in world.images.images
    assert len(world.generator.received) == 4


def test_a_revised_item_gets_a_new_image() -> None:
    world = World()
    world.render()
    [tee] = world.wardrobe.get_many([ItemId("tee")])
    world.wardrobe.save(tee.revise(details("tee", warmth=2)))

    world.render()

    assert world.key(A) in world.images.images
    assert len(world.generator.received) == 4


def test_rendering_needs_a_curated_day() -> None:
    with pytest.raises(DayNotFound):
        World().render(date(2027, 1, 1))


def test_get_outfit_image_returns_the_image_or_nothing() -> None:
    world = World()
    world.render()

    assert GetOutfitImage(world.images)(world.key(A)) == Image(b"jeans+sneakers+tee", "image/png")
    assert GetOutfitImage(world.images)(world.key(ids("dress", "boots"))) is None


def test_without_appointments_or_a_user_photo_the_scene_is_neutral() -> None:
    world = World()

    world.render()

    assert world.generator.scenes == [(None, None)] * 3


def test_the_scene_follows_the_strictest_dress_code_of_the_appointments() -> None:
    world = World((appointment("coffee with Sam"), appointment("board meeting")))

    world.render()

    assert world.generator.scenes == [(DressCode.BUSINESS, None)] * 3
    assert world.key(A, DressCode.BUSINESS) in world.images.images
    assert world.key(A) not in world.images.images


def test_the_users_photo_is_passed_and_keys_the_image() -> None:
    world = World()
    ref = world.user_photo.put(ME)

    world.render()

    assert world.generator.scenes == [(None, ME)] * 3
    assert set(world.images.images) == {world.key(o, None, ref) for o in (A, B, C)}


def test_a_new_user_photo_renders_the_outfits_again() -> None:
    world = World()
    world.render()

    world.user_photo.put(ME)
    world.render()

    assert len(world.generator.received) == 6
