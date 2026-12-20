"""How the web UI words dates, the weather, appointments, items and places."""

from __future__ import annotations

from collections.abc import Iterable, Sequence
from datetime import date

from outfit_planner.application.ports import Place
from outfit_planner.domain.context import Appointment, DailyWeather
from outfit_planner.domain.wardrobe import MAX_WARMTH, ClothingItem, DressCode

RAIN_WORTH_SAYING = 20
RAIN_LIKELY = 50


def long_date(day: date) -> str:
    return f"{day:%A} {day.day} {day:%B}"


def short_date(day: date) -> str:
    return f"{day:%a} {day.day} {day:%b}"


def weather_sentence(weather: DailyWeather | None) -> str:
    if weather is None:
        return "Weather is unavailable, so these outfits ignore the forecast."
    parts = [_temperatures(weather)]
    if weather.summary:
        parts.append(weather.summary)
    if weather.precipitation_probability >= RAIN_WORTH_SAYING:
        parts.append(f"{weather.precipitation_probability} % chance of rain")
    return ", ".join(parts) + "."


def weather_short(weather: DailyWeather | None) -> str:
    if weather is None:
        return "No forecast"
    if weather.precipitation_probability >= RAIN_LIKELY:
        return f"{_temperatures(weather)}, rain likely"
    return ", ".join([_temperatures(weather), *([weather.summary] if weather.summary else [])])


def appointments_sentence(appointments: Sequence[Appointment] | None) -> str:
    """Empty when there are none or the calendar was unavailable, so the line is left out."""
    return " ".join(_appointment(each) for each in appointments or ())


def dress_code_name(code: DressCode) -> str:
    return code.name.lower().replace("_", " ")


def names(items: Iterable[ClothingItem]) -> str:
    return ", ".join(item.details.name for item in items)


def item_meta(item: ClothingItem) -> str:
    """For example: Top. Warmth 3 of 5. Casual and smart casual. Waterproof."""
    details = item.details
    codes = _listed([dress_code_name(code) for code in sorted(details.dress_codes)])
    parts = [details.category.value, f"warmth {details.warmth} of {MAX_WARMTH}", codes]
    if details.waterproof:
        parts.append("waterproof")
    return " ".join(part[:1].upper() + part[1:] + "." for part in parts)


def wardrobe_count(items: int, washing: int) -> str:
    count = f"{items} item{'' if items == 1 else 's'}."
    if not washing:
        return count
    return f"{count} {washing} {'is' if washing == 1 else 'are'} in the wash."


def _listed(words: list[str]) -> str:
    return " and ".join([", ".join(words[:-1]), words[-1]]) if len(words) > 1 else words[0]


def _temperatures(weather: DailyWeather) -> str:
    low, high = round(weather.min_temp_c), round(weather.max_temp_c)
    return f"{high} °C" if low == high else f"{low} to {high} °C"


def _appointment(appointment: Appointment) -> str:
    text = f"{appointment.start:%H:%M} {appointment.title}"
    if appointment.dress_code is not None:
        text += f", which asks for {dress_code_name(appointment.dress_code)}"
    return text + "."


def place_name(place: Place) -> str:
    """The place with its region and country, each named once: "Paris, Texas, United States",
    but "Berlin, Germany"."""
    parts = (place.name, place.region, place.country)
    return ", ".join(dict.fromkeys(part for part in parts if part))


def place_area(place: Place) -> str:
    """Where the place lies, without its own name, and its time zone."""
    area = place_name(place).removeprefix(place.name).removeprefix(", ")
    return f"{area} · {place.timezone}" if area else place.timezone
