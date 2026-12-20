from datetime import timedelta

import pytest

from outfit_planner.application.curate_day import CurateDay
from outfit_planner.application.day_view import GetDaySupply
from outfit_planner.application.reroll_day import RerollDay, UndoReroll
from outfit_planner.domain.curation import RuleBasedCurator
from outfit_planner.domain.errors import (
    AlreadyWorn,
    DayNotFound,
    NotEnoughOutfits,
    NothingToUndo,
    PastDay,
)
from outfit_planner.domain.outfit import Outfit
from outfit_planner.domain.suggestion import DailySuggestion
from outfit_planner.domain.supply import WEARABLE, Supply, ToAdd
from outfit_planner.domain.wardrobe import Category, ItemId, WashCycle
from tests.builders import DAY, appointment, context, details, ids, item, wardrobe, weather
from tests.fakes import (
    FixedClock,
    InMemorySuggestions,
    InMemoryWardrobe,
    ScriptedCurator,
    StaticAppointments,
    StaticWeather,
)

A = ids("tee", "jeans", "sneakers")
B = ids("sweater", "jeans", "boots")
C = ids("dress", "sneakers")
D = ids("dress", "boots")
E = ids("tee", "shorts", "sneakers")
F = ids("sweater", "shorts", "boots")
G = ids("tee", "jeans", "boots")
H = ids("sweater", "jeans", "sneakers")
J = ids("dress", "sneakers", "coat")


class World:
    def __init__(self) -> None:
        self.wardrobe = InMemoryWardrobe(wardrobe())
        self.suggestions = InMemorySuggestions()
        self.weather = StaticWeather(weather(2, 8, rain=70))
        self.appointments = StaticAppointments([appointment("Board meeting")])
        self.curator = ScriptedCurator([A, B, C, D, E, F])
        self.clock = FixedClock(DAY)

    def curate(self) -> CurateDay:
        return CurateDay(
            self.wardrobe,
            self.suggestions,
            self.weather,
            self.appointments,
            self.curator,
            self.clock,
        )

    def reroll(self) -> RerollDay:
        return RerollDay(self.wardrobe, self.suggestions, self.curator, self.clock)


def test_curating_saves_the_day_with_its_context() -> None:
    world = World()

    day = world.curate()(DAY)

    assert world.suggestions.get(DAY) == day
    assert list(day.current_round) == [Outfit(A), Outfit(B), Outfit(C)]
    assert day.weather == world.weather.weather
    assert day.appointments == (appointment("Board meeting"),)


def test_curating_twice_returns_the_saved_day_without_curating_again() -> None:
    world = World()
    first = world.curate()(DAY)
    world.curator.proposals = [D, E, F]

    assert world.curate()(DAY) == first
    assert (len(world.curator.seen), world.weather.calls) == (1, 1)


def test_unavailable_sources_leave_their_context_empty() -> None:
    world = World()
    world.weather.weather = None
    world.appointments.appointments = None

    day = world.curate()(DAY)

    assert (day.weather, day.appointments) == (None, None)
    assert len(day.current_round) == 3


def test_a_past_day_keeps_its_outfits_and_one_without_any_gets_none() -> None:
    world = World()
    kept = world.curate()(DAY)
    world.clock.day = DAY + timedelta(days=1)

    shown = world.curate()(DAY)
    with pytest.raises(PastDay):
        world.curate()(DAY - timedelta(days=1))

    assert shown == kept
    assert world.suggestions.get(DAY - timedelta(days=1)) is None
    assert (len(world.curator.seen), world.weather.calls) == (1, 1)


def test_a_later_day_is_curated_ahead() -> None:
    world = World()

    tomorrow = world.curate()(DAY + timedelta(days=1))

    assert world.suggestions.get(DAY + timedelta(days=1)) == tomorrow


def test_reroll_is_refused_once_the_day_is_over() -> None:
    world = World()
    kept = world.curate()(DAY)
    world.clock.day = DAY + timedelta(days=1)

    with pytest.raises(PastDay):
        world.reroll()(DAY)

    assert world.suggestions.get(DAY) == kept


def test_reroll_keeps_the_days_context_and_saves_a_new_round() -> None:
    world = World()
    world.curate()(DAY)
    world.weather.weather = weather(20, 25)

    day = world.reroll()(DAY)

    assert list(day.current_round) == [Outfit(D), Outfit(E), Outfit(F)]
    rerolled_in = world.curator.seen[-1]
    assert rerolled_in.weather == day.weather == weather(2, 8, rain=70)
    assert rerolled_in.appointments == (appointment("Board meeting"),)
    assert rerolled_in.offered == {Outfit(A), Outfit(B), Outfit(C)}
    assert world.suggestions.get(DAY) == day


def test_a_wardrobe_of_one_outfit_offers_it_and_says_what_to_add() -> None:
    world = World()
    world.wardrobe = InMemoryWardrobe(
        [
            item("tee", Category.TOP),
            item("jeans", Category.BOTTOM),
            item("sneakers", Category.SHOES),
        ]
    )
    curator = RuleBasedCurator()
    curate = CurateDay(
        world.wardrobe, world.suggestions, world.weather, world.appointments, curator, world.clock
    )

    day = curate(DAY)

    assert list(day.current_round) == [Outfit(A)]
    assert GetDaySupply(world.wardrobe, world.suggestions)(DAY) == Supply(
        outfits=1, new=0, in_wash=0, to_add=ToAdd(2, WEARABLE)
    )
    with pytest.raises(NotEnoughOutfits):
        RerollDay(world.wardrobe, world.suggestions, curator, world.clock)(DAY)


def test_reroll_is_refused_once_something_is_worn() -> None:
    world = World()
    world.suggestions.save(world.curate()(DAY).choose(1))

    with pytest.raises(AlreadyWorn):
        world.reroll()(DAY)


def test_reroll_needs_a_curated_day() -> None:
    with pytest.raises(DayNotFound):
        World().reroll()(DAY)


def test_undoing_a_reroll_saves_the_round_before_and_the_next_reroll_draws_past_both() -> None:
    world = World()
    world.curate()(DAY)
    world.reroll()(DAY)
    world.curator.proposals = [A, B, C, D, E, F, G, H, J]

    undone = UndoReroll(world.suggestions)(DAY)
    again = world.reroll()(DAY)

    assert list(undone.current_round) == [Outfit(A), Outfit(B), Outfit(C)]
    assert world.curator.seen[-1].offered == {Outfit(each) for each in (A, B, C, D, E, F)}
    assert list(again.current_round) == [Outfit(G), Outfit(H), Outfit(J)]
    assert world.suggestions.get(DAY) == again


def test_undoing_a_reroll_needs_one_and_a_curated_day() -> None:
    world = World()
    with pytest.raises(DayNotFound):
        UndoReroll(world.suggestions)(DAY)
    world.curate()(DAY)

    with pytest.raises(NothingToUndo):
        UndoReroll(world.suggestions)(DAY)


def test_wash_cycles_count_wears_older_than_four_weeks() -> None:
    world = World()
    jeans = world.wardrobe.get_many([ItemId("jeans")])[0]
    world.wardrobe.save(jeans.revise(details("jeans", Category.BOTTOM, wash=WashCycle(2, 1))))
    for days_ago in (40, 1):
        world.suggestions.save(
            DailySuggestion.start(context(day=DAY - timedelta(days=days_ago)), [C, D, E]).wear(
                Outfit(A)
            )
        )

    day = world.curate()(DAY)

    assert list(day.current_round) == [Outfit(C), Outfit(D), Outfit(E)]


def test_what_was_worn_today_ranks_below_tomorrows_first_three() -> None:
    world = World()
    world.weather.weather = None
    world.appointments.appointments = []
    curate = CurateDay(
        world.wardrobe,
        world.suggestions,
        world.weather,
        world.appointments,
        RuleBasedCurator(),
        world.clock,
    )
    today = curate(DAY)
    world.suggestions.save(today.choose(0))

    tomorrow = curate(DAY + timedelta(days=1))

    assert today.current_round[0] not in tomorrow.current_round
