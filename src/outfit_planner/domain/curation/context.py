"""Everything curation knows about the day it curates for."""

from __future__ import annotations

from collections.abc import Sequence
from dataclasses import dataclass
from datetime import date

from outfit_planner.domain.appointments import Appointment, required_formality
from outfit_planner.domain.history import ChosenOutfit
from outfit_planner.domain.wardrobe import Formality
from outfit_planner.domain.weather import DailyWeather

# Outfit warmth (1..10) wanted at a felt temperature: 1 at 25 °C and above,
# one more step for every 3.5 °C colder, capped at 10 (about -6 °C).
_WARMTH_AT_HOT_C = 25.0
_DEGREES_PER_WARMTH_STEP = 3.5
MIN_OUTFIT_WARMTH = 1.0
MAX_OUTFIT_WARMTH = 10.0


@dataclass(frozen=True)
class CurationContext:
    day: date
    weather: DailyWeather
    appointments: Sequence[Appointment] = ()
    history: Sequence[ChosenOutfit] = ()
    """Outfits chosen before ``day``."""

    @property
    def target_warmth(self) -> float:
        steps = (_WARMTH_AT_HOT_C - self.weather.felt_temperature_c) / _DEGREES_PER_WARMTH_STEP
        return min(MAX_OUTFIT_WARMTH, max(MIN_OUTFIT_WARMTH, MIN_OUTFIT_WARMTH + steps))

    @property
    def required_formality(self) -> Formality:
        return required_formality(self.appointments)
