"""How the command line shows a day, the weather and the wardrobe, as plain text."""

from __future__ import annotations

from collections.abc import Mapping, Sequence

from outfit_planner.domain.context import Appointment, DailyWeather
from outfit_planner.domain.outfit import Outfit
from outfit_planner.domain.suggestion import DailySuggestion
from outfit_planner.domain.wardrobe import Category, ClothingItem, ItemId

SHORT_ID = 8
CATEGORY_ORDER = {category: rank for rank, category in enumerate(Category)}


def format_day(day: DailySuggestion, items: Mapping[ItemId, ClothingItem]) -> str:
    lines = [day.day.isoformat(), format_weather(day.weather)]
    lines.append(format_appointments(day.appointments))
    for number, outfit in enumerate(day.current_round, start=1):
        chosen = " (chosen)" if day.chosen_index == number - 1 else ""
        lines.append(f"{number}. {format_outfit(outfit, items)}{chosen}")
    if day.worn is not None and day.chosen_index is None:
        lines.append(f"worn: {format_outfit(day.worn, items)}")
    return "\n".join(lines)


def format_weather(weather: DailyWeather | None) -> str:
    if weather is None:
        return "weather: unavailable"
    parts = [
        f"{weather.min_temp_c:g} to {weather.max_temp_c:g} °C",
        f"{weather.precipitation_probability} % rain",
        f"wind {weather.wind_speed_kmh:g} km/h",
    ]
    return "weather: " + ", ".join([weather.summary, *parts] if weather.summary else parts)


def format_appointments(appointments: Sequence[Appointment] | None) -> str:
    if appointments is None:
        return "appointments: unavailable"
    if not appointments:
        return "no appointments"
    times = (f"{each.start:%H:%M}-{each.end:%H:%M} {each.title}" for each in appointments)
    return "appointments: " + ", ".join(times)


def format_outfit(outfit: Outfit, items: Mapping[ItemId, ClothingItem]) -> str:
    worn = sorted((items[item_id] for item_id in outfit.item_ids), key=item_order)
    return ", ".join(item.details.name for item in worn)


def format_item(item: ClothingItem) -> str:
    details = item.details
    codes = ", ".join(code.name.lower() for code in sorted(details.dress_codes))
    short = item.id[:SHORT_ID]
    return f"{short}  {item.category.value:<9}  {details.name}  warmth {details.warmth}  {codes}"


def item_order(item: ClothingItem) -> tuple[int, str]:
    return (CATEGORY_ORDER[item.category], item.details.name)
