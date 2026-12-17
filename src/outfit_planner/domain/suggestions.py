"""A day's curated outfit suggestions."""

from __future__ import annotations

from collections.abc import Mapping
from dataclasses import dataclass, field
from datetime import date

from outfit_planner.domain.outfit import Outfit, OutfitKey

SUGGESTIONS_PER_DAY = 3


@dataclass(frozen=True)
class OutfitImage:
    """A rendered picture of an outfit, addressed by URL or storage URI."""

    uri: str


@dataclass(frozen=True)
class Suggestion:
    outfit: Outfit
    score: float
    breakdown: Mapping[str, float] = field(default_factory=dict)
    compromises: tuple[str, ...] = ()
    """Rules this outfit breaks; non-empty only when the wardrobe had no better option."""
    image: OutfitImage | None = None


@dataclass(frozen=True)
class DailySuggestions:
    day: date
    suggestions: tuple[Suggestion, ...]

    def find(self, key: OutfitKey) -> Suggestion | None:
        return next((s for s in self.suggestions if s.outfit.key == key), None)
