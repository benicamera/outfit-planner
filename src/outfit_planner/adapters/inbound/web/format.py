"""How the web UI words dates, the weather, appointments and items."""

from __future__ import annotations

from collections.abc import Iterable, Sequence
from datetime import date, timedelta

from outfit_planner.domain.context import Appointment, DailyWeather
from outfit_planner.domain.wardrobe import MAX_WARMTH, ClothingItem, DressCode

ONE_DAY = timedelta(days=1)
RAIN_WORTH_SAYING = 20
RAIN_LIKELY = 50


def long_date(day: date) -> str:
    return f"{day:%A} {day.day} {day:%B}"


def short_date(day: date) -> str:
    return f"{day:%a} {day.day} {day:%b}"


def day_title(day: date, today: date) -> str:
    """The long date, with the year when it is not this year's."""
    return long_date(day) if day.year == today.year else f"{long_date(day)} {day.year}"


def when(day: date, today: date) -> str:
    """The day as a sentence ends with it: today, yesterday, or on Monday 1 June."""
    names = {today: "today", today + ONE_DAY: "tomorrow", today - ONE_DAY: "yesterday"}
    return names.get(day) or f"on {day_title(day, today)}"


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
