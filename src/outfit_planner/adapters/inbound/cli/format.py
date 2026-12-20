"""How the command line shows a day, the weather, the wardrobe and what to add to it, as plain
text."""

from __future__ import annotations

from collections.abc import Mapping, Sequence

from outfit_planner.adapters.inbound.web.format import OUTFIT_RULE, items_to_add
from outfit_planner.application.wardrobe import item_order
from outfit_planner.domain.context import Appointment, DailyWeather
from outfit_planner.domain.outfit import Outfit
from outfit_planner.domain.suggestion import OUTFITS_PER_ROUND, DailySuggestion
from outfit_planner.domain.supply import Supply
from outfit_planner.domain.wardrobe import Category, ClothingItem, DressCode, ItemId

SHORT_ID = 8
CATEGORY_WIDTH = max(len(category.value) for category in Category)


def dress_code_name(code: DressCode) -> str:
    """The dress code as the command line spells it, with a hyphen like `one-piece`."""
    return code.name.lower().replace("_", "-")


def format_day(day: DailySuggestion, items: Mapping[ItemId, ClothingItem]) -> str:
    lines = [day.day.isoformat(), format_weather(day.weather)]
    lines.append(format_appointments(day.appointments))
    for number, outfit in enumerate(day.current_round, start=1):
        chosen = " (chosen)" if day.chosen_index == number - 1 else ""
        lines.append(f"{number}. {format_outfit(outfit, items)}{chosen}")
    if day.worn is not None and day.chosen_index is None:
        lines.append(f"worn: {format_outfit(day.worn, items)}")
    return "\n".join(lines)


def format_supply(supply: Supply) -> str:
    """Why a round has fewer than three outfits, and what to add for more."""
    if supply.outfits >= OUTFITS_PER_ROUND:
        return "these are the last new outfits for the day" if not supply.new else ""
    if supply.outfits:
        plural = "" if supply.outfits == 1 else "s"
        parts = [f"your wardrobe makes only {supply.outfits} outfit{plural} for the day"]
    else:
        parts = ["your wardrobe makes no outfit for the day"]
    if supply.in_wash:
        parts.append(f"{supply.in_wash} of your clothes in the wash")
    if not supply.outfits:
        parts.append(OUTFIT_RULE.removesuffix(".").lower())
    if supply.to_add is not None:
        goal = "three" if supply.outfits else "a first one"
        parts.append(f"add {items_to_add(supply.to_add)} to get {goal}")
    return "; ".join(parts)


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


def format_items(items: Sequence[ClothingItem]) -> str:
    """One line per item, in columns: short id, category, name, warmth and dress codes."""
    width = max((len(item.details.name) for item in items), default=0)
    lines: list[str] = []
    for item in items:
        details = item.details
        codes = ", ".join(dress_code_name(code) for code in sorted(details.dress_codes))
        lines.append(
            f"{item.id[:SHORT_ID]}  {item.category.value:<{CATEGORY_WIDTH}}  "
            f"{details.name:<{width}}  warmth {details.warmth}  {codes}"
        )
    return "\n".join(lines)
