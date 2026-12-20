from datetime import date, timedelta

import pytest

from outfit_planner.application.curate_day import CurateDay
from outfit_planner.application.day_view import DayView, GetDaySupply, GetDayView, ImageState
from outfit_planner.application.ports import Image
from outfit_planner.application.render_day_images import (
    CollectImages,
    PlanDayRenders,
    RenderDayImages,
)
from outfit_planner.application.reroll_day import RerollDay
from outfit_planner.application.wear import ChooseOutfit, RecordWornOutfit
from outfit_planner.domain.errors import DayNotFound
from outfit_planner.domain.outfit import outfit_key
from outfit_planner.domain.wardrobe import ClothingItem, ItemId
from tests.builders import DAY, ids, wardrobe, weather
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

A = ids("tee", "jeans", "sneakers")
B = ids("sweater", "jeans", "boots")
C = ids("dress", "sneakers")
D = ids("tee", "shorts", "boots")
E = ids("sweater", "shorts", "sneakers")
F = ids("dress", "boots", "coat")
G = ids("tee", "jeans", "boots")
H = ids("sweater", "jeans", "sneakers")
J = ids("dress", "sneakers", "coat")


class World:
    def __init__(self) -> None:
        self.photos = InMemoryPhotoStore()
        self.wardrobe = InMemoryWardrobe(
            ClothingItem(i.id, i.details, self.photos.put(Image(i.id.encode(), "image/jpeg")))
            for i in wardrobe()
        )
        self.suggestions = InMemorySuggestions()
        self.images = InMemoryImageStore()
        self.renders = InMemoryRenders()
        self.clock = FixedClock(DAY)
        self.generator = FakeImageGenerator()
        self.curator = ScriptedCurator([A, B, C, D, E, F, G, H, J])
        self.plan = PlanDayRenders(self.wardrobe, self.suggestions, InMemoryUserPhoto())
        CurateDay(
            self.wardrobe,
            self.suggestions,
            StaticWeather(weather(3, 9, rain=60)),
            StaticAppointments(),
            self.curator,
            self.clock,
        )(DAY)

    def view(self, day: date = DAY) -> DayView:
        supply = GetDaySupply(self.wardrobe, self.suggestions)
        return GetDayView(
            self.plan, supply, self.suggestions, self.wardrobe, self.images, self.renders
        )(day)

    def start_renders(self) -> None:
        RenderDayImages(
            self.plan,
            self.photos,
            self.generator,
            self.images,
            self.renders,
            self.clock,
            InMemoryCosts(),
            daily_budget=100,
        )(DAY)

    def collect(self) -> None:
        timeout = timedelta(minutes=30)
        CollectImages(self.generator, self.images, self.renders, self.clock, timeout)()


def names(items: list[ClothingItem]) -> list[str]:
    return [item.details.name for item in items]


def test_the_view_holds_the_current_outfits_with_items_in_category_order() -> None:
    view = World().view()

    assert view.day == DAY
    assert view.weather == weather(3, 9, rain=60)
    assert view.appointments == ()
    assert [names(outfit.items) for outfit in view.outfits] == [
        ["tee", "jeans", "sneakers"],
        ["sweater", "jeans", "boots"],
        ["dress", "sneakers"],
    ]
    assert [outfit.number for outfit in view.outfits] == [1, 2, 3]
    assert (view.can_reroll, view.worn_elsewhere, view.earlier) == (True, None, [])


def test_each_outfit_is_keyed_by_its_image() -> None:
    world = World()

    view = world.view()

    assert [outfit.key for outfit in view.outfits] == [
        outfit_key(world.wardrobe.get_many(outfit)) for outfit in (A, B, C)
    ]


def test_images_wait_until_their_render_starts_and_are_ready_once_collected() -> None:
    world = World()
    waiting = world.view()
    world.start_renders()
    rendering = world.view()
    world.collect()
    ready = world.view()

    assert [outfit.image for outfit in waiting.outfits] == [ImageState.WAITING] * 3
    assert [outfit.image for outfit in rendering.outfits] == [ImageState.RENDERING] * 3
    assert [outfit.image for outfit in ready.outfits] == [ImageState.READY] * 3


def test_an_image_whose_render_failed_is_failed_until_it_starts_again() -> None:
    world = World()
    world.generator.failing = {frozenset(B)}
    world.start_renders()
    world.collect()
    failed = world.view()

    world.start_renders()

    images = [outfit.image for outfit in failed.outfits]
    assert images == [ImageState.READY, ImageState.FAILED, ImageState.READY]
    assert world.view().outfits[1].image == ImageState.RENDERING


def test_a_chosen_outfit_is_worn_and_ends_the_rerolls() -> None:
    world = World()
    ChooseOutfit(world.suggestions)(DAY, 1)

    view = world.view()

    assert [outfit.worn for outfit in view.outfits] == [False, True, False]
    assert (view.can_reroll, view.worn_elsewhere) == (False, None)


def test_a_day_with_no_new_outfit_left_ends_the_rerolls() -> None:
    world = World()
    for name in ("sweater", "shorts", "boots", "coat"):
        [kept] = world.wardrobe.get_many([ItemId(name)])
        world.wardrobe.save(kept.retire())

    view = world.view()

    assert (view.supply.outfits, view.supply.new, view.can_reroll) == (2, 0, False)


def test_an_outfit_worn_from_outside_the_round_is_shown_apart() -> None:
    world = World()
    RecordWornOutfit(world.suggestions, world.wardrobe)(DAY, ids("dress", "boots", "coat"))

    view = world.view()

    assert [outfit.worn for outfit in view.outfits] == [False] * 3
    assert view.worn_elsewhere is not None
    assert names(view.worn_elsewhere) == ["dress", "coat", "boots"]
    assert not view.can_reroll


def test_earlier_rounds_are_listed_latest_first() -> None:
    world = World()
    reroll = RerollDay(world.wardrobe, world.suggestions, world.curator, world.clock)
    reroll(DAY)
    reroll(DAY)

    view = world.view()

    assert [names(outfit.items) for outfit in view.outfits] == [
        ["tee", "jeans", "boots"],
        ["sweater", "jeans", "sneakers"],
        ["dress", "coat", "sneakers"],
    ]
    assert [outfit.number for outfit in view.earlier] == [1, 2, 3] * 2
    assert [names(outfit.items) for outfit in view.earlier] == [
        ["tee", "shorts", "boots"],
        ["sweater", "shorts", "sneakers"],
        ["dress", "coat", "boots"],
        ["tee", "jeans", "sneakers"],
        ["sweater", "jeans", "boots"],
        ["dress", "sneakers"],
    ]


def test_an_earlier_outfit_worn_again_counts_as_worn_elsewhere() -> None:
    world = World()
    RerollDay(world.wardrobe, world.suggestions, world.curator, world.clock)(DAY)
    RecordWornOutfit(world.suggestions, world.wardrobe)(DAY, [ItemId(i) for i in C])

    view = world.view()

    assert view.worn_elsewhere is not None
    assert names(view.worn_elsewhere) == ["dress", "sneakers"]
    assert [outfit.worn for outfit in view.earlier] == [False, False, True]


def test_an_earlier_outfit_keeps_the_picture_drawn_while_it_was_shown() -> None:
    world = World()
    world.start_renders()
    world.collect()
    drawn = [outfit.key for outfit in world.view().outfits]
    RerollDay(world.wardrobe, world.suggestions, world.curator, world.clock)(DAY)

    view = world.view()

    assert [outfit.key for outfit in view.earlier] == drawn
    assert [outfit.image for outfit in view.earlier] == [ImageState.READY] * 3
    assert [outfit.image for outfit in view.outfits] == [ImageState.WAITING] * 3


def test_a_day_that_was_not_curated_has_no_view() -> None:
    with pytest.raises(DayNotFound):
        World().view(date(2027, 1, 1))
