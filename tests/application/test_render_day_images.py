import logging
from datetime import date, timedelta

import pytest

from outfit_planner.application.curate_day import CurateDay
from outfit_planner.application.ports import (
    Charge,
    FailureReason,
    Image,
    RenderFailed,
    Rendering,
)
from outfit_planner.application.render_day_images import (
    Collected,
    CollectImages,
    GetOutfitImage,
    PlanDayRenders,
    RenderDayImages,
    Started,
)
from outfit_planner.application.reroll_day import RerollDay
from outfit_planner.application.wear import ChooseOutfit
from outfit_planner.domain.context import Appointment
from outfit_planner.domain.errors import DayNotFound
from outfit_planner.domain.outfit import OutfitKey, outfit_key
from outfit_planner.domain.wardrobe import ClothingItem, DressCode, ItemId, PhotoRef
from tests.builders import DAY, appointment, details, ids, wardrobe
from tests.fakes import (
    FakeImageGenerator,
    FixedClock,
    InMemoryCosts,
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
D = ids("tee", "shorts", "boots")
E = ids("sweater", "shorts", "sneakers")
F = ids("dress", "boots", "coat")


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
        self.costs = InMemoryCosts()
        self.budget = 100.0
        self.clock = FixedClock(DAY)
        self.curator = ScriptedCurator([A, B, C, D, E, F])
        CurateDay(
            self.wardrobe,
            self.suggestions,
            StaticWeather(None),
            StaticAppointments(list(appointments)),
            self.curator,
            self.clock,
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
            plan,
            self.photos,
            self.generator,
            self.images,
            self.renders,
            self.clock,
            self.costs,
            self.budget,
        )(day)

    def collect(self) -> Collected:
        return CollectImages(self.generator, self.images, self.renders, self.clock, TIMEOUT)()

    def wait(self, minutes: float) -> None:
        self.clock.moment += timedelta(minutes=minutes)

    def reroll(self) -> None:
        RerollDay(self.wardrobe, self.suggestions, self.curator, self.clock)(DAY)

    def next_day(self) -> None:
        self.wait(24 * 60)
        self.clock.day += timedelta(days=1)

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


def test_each_started_render_is_charged_to_the_ledger() -> None:
    world = World()
    world.generator.cost = 4.5

    world.start()

    assert world.costs.charges == [
        Charge(DAY, world.clock.now(), world.key(outfit), 4.5) for outfit in (A, B, C)
    ]


def test_the_days_first_three_pictures_start_whatever_the_budget() -> None:
    world = World()
    world.budget = 0

    started = world.start()

    assert started == Started(3, [])


def test_new_outfits_are_drawn_whole_while_the_budget_is_not_spent() -> None:
    world = World()
    world.budget = 35
    world.generator.cost = 10
    world.render()

    world.reroll()
    started = world.start()

    assert started == Started(3, [])
    assert sum(charge.credits or 0 for charge in world.costs.charges) == 60


def test_new_outfits_are_not_drawn_once_the_budget_is_spent() -> None:
    world = World()
    world.budget = 25
    world.generator.cost = 10
    world.render()

    world.reroll()
    started = world.start()

    detail = "today's budget of 25 credits is spent"
    over = RenderFailed(FailureReason.OVER_BUDGET, detail, world.clock.now(), attempts=0)
    assert started == Started(0, [over, over, over])
    assert len(world.generator.received) == 3


def test_new_outfits_kept_back_by_the_budget_are_drawn_the_next_day() -> None:
    world = World()
    world.budget = 25
    world.generator.cost = 10
    world.render()
    world.reroll()
    world.start()

    world.next_day()
    again = world.start(DAY)

    assert again == Started(3, [])
    days = [charge.day for charge in world.costs.charges]
    assert days == [DAY] * 3 + [DAY + timedelta(days=1)] * 3


def test_a_retry_waits_for_the_budget_and_is_no_try() -> None:
    world = World()
    world.budget = 25
    world.generator.cost = 10
    world.generator.failing = {frozenset(B)}
    world.render()

    again = world.start()

    assert again.started == 0
    assert [failure.reason for failure in again.failures] == [FailureReason.OVER_BUDGET]
    assert world.failure(B).attempts == 1
    assert len(world.generator.received) == 3


def test_a_render_whose_cost_is_unknown_is_recorded_and_costs_nothing() -> None:
    world = World()
    world.budget = 1
    world.generator.cost = None
    world.render()

    world.reroll()
    started = world.start()

    assert started == Started(3, [])
    assert [charge.credits for charge in world.costs.charges] == [None] * 6


def test_a_failing_outfit_is_tried_three_times_until_its_failure_is_forgotten() -> None:
    world = World()
    world.generator.failing = {frozenset(B)}

    for _ in range(6):
        world.render()

    assert len(world.generator.received) == 2 + 3
    assert world.failure(B).attempts == 3
    world.next_day()
    world.collect()
    world.render()
    assert len(world.generator.received) == 2 + 3 + 1


def test_a_moderated_outfit_is_never_started_again() -> None:
    world = World()
    world.generator.moderated = {frozenset(B)}

    world.render()
    for _ in range(3):
        world.next_day()
        world.render(DAY)

    assert len(world.generator.received) == 3
    failure = world.failure(B)
    assert (failure.reason, failure.detail) == (FailureReason.MODERATED, "content moderated")


def test_a_render_that_does_not_start_counts_as_a_try() -> None:
    world = World()
    world.generator.refused = {frozenset(C)}

    for _ in range(4):
        world.start()

    assert world.failure(C).attempts == 3
    assert world.costs.charges == [
        Charge(DAY, world.clock.now(), world.key(outfit), 10.0) for outfit in (A, B)
    ]


def test_once_an_outfit_is_worn_the_others_are_still_drawn() -> None:
    world = World()
    ChooseOutfit(world.suggestions)(DAY, 1)

    started = world.start()

    assert started == Started(3, [])
