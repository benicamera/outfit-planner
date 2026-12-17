"""Composition root: the only place that instantiates adapters and wires them into use cases.

Only in-memory adapters exist so far; real weather, calendar, storage and image
adapters are wired here once they are written.
"""

from __future__ import annotations

from collections.abc import Iterable
from dataclasses import dataclass

from outfit_planner.adapters.outbound.in_memory import (
    FixedWeather,
    InMemoryAppointments,
    InMemoryOutfitHistory,
    InMemorySuggestions,
    InMemoryWardrobe,
    PlaceholderImageGenerator,
)
from outfit_planner.adapters.outbound.score_ranker import ScoreRanker
from outfit_planner.adapters.outbound.system_clock import SystemClock
from outfit_planner.application.choose_outfit import ChooseOutfit
from outfit_planner.application.curate_daily_outfits import CurateDailyOutfits
from outfit_planner.application.manage_wardrobe import ManageWardrobe
from outfit_planner.application.ports import Clock, WeatherProvider
from outfit_planner.domain.appointments import Appointment
from outfit_planner.domain.wardrobe import ClothingItem


@dataclass(frozen=True)
class App:
    curate_daily_outfits: CurateDailyOutfits
    choose_outfit: ChooseOutfit
    manage_wardrobe: ManageWardrobe


def build_in_memory_app(
    weather: WeatherProvider | None = None,
    items: Iterable[ClothingItem] = (),
    appointments: Iterable[Appointment] = (),
    clock: Clock | None = None,
) -> App:
    wardrobe = InMemoryWardrobe(items)
    history = InMemoryOutfitHistory()
    suggestions = InMemorySuggestions()
    return App(
        curate_daily_outfits=CurateDailyOutfits(
            wardrobe=wardrobe,
            history=history,
            suggestions=suggestions,
            weather=weather or FixedWeather(),
            appointments=InMemoryAppointments(appointments),
            ranker=ScoreRanker(),
            images=PlaceholderImageGenerator(),
            clock=clock or SystemClock(),
        ),
        choose_outfit=ChooseOutfit(suggestions=suggestions, history=history),
        manage_wardrobe=ManageWardrobe(wardrobe=wardrobe),
    )
