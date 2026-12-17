"""Outbound ports: what the use cases need from the outside world.

Adapters implement these; the use cases never know which provider is behind them.
"""

from __future__ import annotations

from collections.abc import Sequence
from datetime import date
from typing import Protocol

from outfit_planner.domain.appointments import Appointment
from outfit_planner.domain.curation.context import CurationContext
from outfit_planner.domain.curation.scoring import ScoredOutfit
from outfit_planner.domain.history import ChosenOutfit
from outfit_planner.domain.outfit import Outfit
from outfit_planner.domain.suggestions import DailySuggestions, OutfitImage
from outfit_planner.domain.wardrobe import ClothingItem, ItemId
from outfit_planner.domain.weather import DailyWeather


class WardrobeRepository(Protocol):
    def list_items(self) -> Sequence[ClothingItem]: ...
    def get(self, item_id: ItemId) -> ClothingItem | None: ...
    def save(self, item: ClothingItem) -> None: ...
    def remove(self, item_id: ItemId) -> None: ...


class OutfitHistoryRepository(Protocol):
    def list_chosen(self, before: date) -> Sequence[ChosenOutfit]:
        """Every chosen outfit from a day earlier than ``before``."""
        ...

    def record(self, chosen: ChosenOutfit) -> None:
        """Store the choice for its day, replacing an earlier choice for the same day."""
        ...


class SuggestionRepository(Protocol):
    """Remembers each day's suggestions, so they are curated and rendered once a day."""

    def get(self, day: date) -> DailySuggestions | None: ...
    def save(self, suggestions: DailySuggestions) -> None: ...


class WeatherProvider(Protocol):
    def forecast_for(self, day: date) -> DailyWeather: ...


class AppointmentSource(Protocol):
    def appointments_on(self, day: date) -> Sequence[Appointment]: ...


class OutfitRanker(Protocol):
    """Reorders the shortlist, e.g. by score alone or with an LLM's judgement.

    Must return outfits from ``candidates`` only, best first; it may drop some.
    """

    def rank(
        self, candidates: Sequence[ScoredOutfit], context: CurationContext
    ) -> Sequence[ScoredOutfit]: ...


class ImageGenerationFailed(Exception):
    """Raised by an ``OutfitImageGenerator`` that could not render an outfit."""


class OutfitImageGenerator(Protocol):
    def generate(self, outfit: Outfit, context: CurationContext) -> OutfitImage:
        """Render the outfit; raise ``ImageGenerationFailed`` on failure."""
        ...


class Clock(Protocol):
    def today(self) -> date: ...
