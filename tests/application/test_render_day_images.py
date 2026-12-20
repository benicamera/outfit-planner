import logging
from datetime import date, timedelta

import pytest

from outfit_planner.application.curate_day import CurateDay
from outfit_planner.application.ports import FailureReason, Image, RenderFailed, Rendering
from outfit_planner.application.render_day_images import (
    Collected,
    CollectImages,
    GetOutfitImage,
    PlanDayRenders,
    RenderDayImages,
    Started,
)
from outfit_planner.domain.context import Appointment
from outfit_planner.domain.errors import DayNotFound
from outfit_planner.domain.outfit import OutfitKey, outfit_key
from outfit_planner.domain.wardrobe import ClothingItem, DressCode, ItemId, PhotoRef
from tests.builders import DAY, appointment, details, ids, wardrobe
from tests.fakes import (
    FakeImageGenerator,
    FixedClock,
    InMemoryImageStore,
    InMemoryPhotoStore,
    InMemoryRenders,
    InMemorySuggestions,
    InMemoryUserPhoto,
    InMemoryWardrobe,
    ScriptedCurator,
    StaticAppointments,
    StaticWeather,
)

ME = Image(b"me.jpg", "image/jpeg")
TIMEOUT = timedelta(minutes=30)

A = ids("tee", "jeans", "sneakers")
B = ids("sweater", "jeans", "boots")
C = ids("dress", "sneakers")


class World:
    def __init__(
        self, appointments: tuple[Appointment, ...] = (), scene_from_appointments: bool = False
    ) -> None:
        self.scene_from_appointments = scene_from_appointments
        self.photos = InMemoryPhotoStore()
        self.wardrobe = InMemoryWardrobe(self._with_stored_photos(wardrobe()))
        self.suggestions = InMemorySuggestions()
        self.generator = FakeImageGenerator()
        self.images = InMemoryImageStore()
        self.user_photo = InMemoryUserPhoto()
        self.renders = InMemoryRenders()
        self.clock = FixedClock(DAY)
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

    def start(self, day: date = DAY) -> Started:
        plan = PlanDayRenders(
            self.wardrobe,
            self.suggestions,
            self.user_photo,
            scene_from_appointments=self.scene_from_appointments,
        )
        return RenderDayImages(
            plan, self.photos, self.generator, self.images, self.renders, self.clock
        )(day)

    def collect(self) -> Collected:
        return CollectImages(self.generator, self.images, self.renders, self.clock, TIMEOUT)()

    def wait(self, minutes: float) -> None:
        self.clock.moment += timedelta(minutes=minutes)

    def lose_photo(self, item_id: str) -> None:
        [item] = self.wardrobe.get_many([ItemId(item_id)])
        del self.photos.photos[item.photo]

    def failure(self, outfit: tuple[ItemId, ...]) -> RenderFailed:
        state = self.renders.states[self.key(outfit)]
        assert isinstance(state, RenderFailed)
        return state

    def render(self, day: date = DAY) -> None:
        """One run of the daily job followed by one run of the collector."""
        self.start(day)
        self.collect()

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


def test_a_failed_render_is_recorded_and_left_for_the_next_run() -> None:
    world = World()
    world.generator.failing = {frozenset(B)}

    world.render()

    assert set(world.images.images) == {world.key(A), world.key(C)}
    assert world.renders.states == {
        world.key(B): RenderFailed(FailureReason.NO_IMAGE, "model unavailable", world.clock.now())
    }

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


def test_by_default_the_appointments_do_not_set_the_scene() -> None:
    world = World((appointment("board meeting"),))

    world.render()

    assert world.generator.scenes == [(None, None)] * 3
    assert world.key(A) in world.images.images


def test_opted_in_the_scene_follows_the_strictest_dress_code_of_the_appointments() -> None:
    world = World(
        (appointment("coffee with Sam"), appointment("board meeting")),
        scene_from_appointments=True,
    )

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


def test_starting_returns_before_any_image_exists() -> None:
    world = World()
    world.generator.checks_needed = 3

    started = world.start()

    assert started == Started(3, [])
    assert world.images.images == {}
    assert set(world.renders.states) == {world.key(A), world.key(B), world.key(C)}


def test_each_collect_asks_once_and_stores_what_is_ready() -> None:
    world = World()
    world.generator.checks_needed = 2
    world.start()

    first = world.collect()
    second = world.collect()

    assert first == Collected(stored=0, failed=0, pending=3)
    assert second == Collected(stored=3, failed=0, pending=0)
    assert world.renders.states == {}
    assert set(world.images.images) == {world.key(A), world.key(B), world.key(C)}


def test_collecting_with_nothing_under_way_does_nothing() -> None:
    world = World()

    assert world.collect() == Collected(0, 0, 0)
    assert world.generator.checks == {}


def test_a_render_under_way_is_not_started_twice() -> None:
    world = World()
    world.generator.checks_needed = 5
    world.start()

    again = world.start()

    assert again == Started(0, [])
    assert len(world.generator.received) == 3


def test_a_render_that_does_not_start_is_reported_and_left_for_the_next_run() -> None:
    world = World()
    world.generator.refused = {frozenset(C)}

    started = world.start()
    world.generator.refused = set()
    again = world.start()

    failure = RenderFailed(FailureReason.NOT_STARTED, "model refused", world.clock.now())
    assert started == Started(2, [failure])
    assert again == Started(1, [])
    assert isinstance(world.renders.states[world.key(C)], Rendering)


def test_a_missing_photo_fails_only_its_outfit_and_the_others_still_start() -> None:
    world = World()
    world.lose_photo("tee")  # only in the first outfit

    started = world.start()

    failure = RenderFailed(
        FailureReason.PHOTO_UNAVAILABLE, "the photo of tee cannot be read", world.clock.now()
    )
    assert started == Started(2, [failure])
    assert world.failure(A) == failure
    submitted = [sorted(item_id for item_id, _ in each) for each in world.generator.received]
    assert submitted == [sorted(B), sorted(C)]


def test_an_outfit_whose_photo_is_back_starts_on_the_next_run() -> None:
    world = World()
    [tee] = world.wardrobe.get_many([ItemId("tee")])
    photo = world.photos.get(tee.photo)
    world.lose_photo("tee")
    world.start()

    world.photos.put(photo)
    again = world.start()

    assert again == Started(1, [])
    assert isinstance(world.renders.states[world.key(A)], Rendering)


def test_a_render_still_not_done_after_the_timeout_fails_and_starts_again() -> None:
    world = World()
    world.generator.checks_needed = 1000
    world.start()

    world.wait(29)
    before = world.collect()
    world.wait(1)
    timed_out = world.collect()
    failure = world.failure(A)
    again = world.start()

    assert before == Collected(stored=0, failed=0, pending=3)
    assert timed_out == Collected(stored=0, failed=3, pending=0)
    assert failure == RenderFailed(
        FailureReason.TIMED_OUT, "no image after 30 minutes", world.clock.now()
    )
    assert again == Started(3, [])
    assert len(world.generator.received) == 6


def test_a_render_ready_at_its_timeout_is_stored() -> None:
    world = World()
    world.generator.checks_needed = 2
    world.start()
    world.collect()

    world.wait(45)
    late = world.collect()

    assert late == Collected(stored=3, failed=0, pending=0)
    assert world.renders.states == {}


def test_a_failure_is_forgotten_after_a_day() -> None:
    world = World()
    world.generator.checks_needed = 1000
    world.generator.refused = {frozenset(C)}
    world.start()

    world.wait(23 * 60)
    world.collect()
    kept = dict(world.renders.states)
    world.wait(60)
    world.collect()

    assert set(kept) == {world.key(A), world.key(B), world.key(C)}
    assert set(world.renders.states) == {world.key(A), world.key(B)}


def test_a_render_that_fails_is_logged_by_its_items_not_its_key(
    caplog: pytest.LogCaptureFixture,
) -> None:
    world = World()
    world.generator.refused = {frozenset(C)}
    world.generator.failing = {frozenset(B)}

    with caplog.at_level(logging.WARNING):
        world.render()

    assert caplog.messages == [
        "rendering dress, sneakers did not start: model refused",
        "rendering an outfit failed: model unavailable",
    ]
