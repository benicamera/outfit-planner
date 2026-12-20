"""How the web UI words dates, the weather, appointments, places, items and what to add to
them."""

from __future__ import annotations

from collections.abc import Iterable, Sequence
from datetime import date

from outfit_planner.application.ports import Place
from outfit_planner.domain.context import Appointment, DailyWeather
from outfit_planner.domain.suggestion import OUTFITS_PER_ROUND
from outfit_planner.domain.supply import WEARABLE, Supply, ToAdd
from outfit_planner.domain.wardrobe import MAX_WARMTH, Category, ClothingItem, DressCode

RAIN_WORTH_SAYING = 20
RAIN_LIKELY = 50
NOUNS = {
    Category.TOP: ("a top", "tops"),
    Category.BOTTOM: ("a bottom", "bottoms"),
    Category.ONE_PIECE: ("a one-piece", "one-pieces"),
    Category.OUTERWEAR: ("a piece of outerwear", "pieces of outerwear"),
    Category.SHOES: ("a pair of shoes", "pairs of shoes"),
}
OUTFIT_RULE = "Each outfit needs a top and a bottom, or a one-piece, and a pair of shoes."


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


def supply_sentence(supply: Supply) -> str:
    """What the wardrobe makes today and what to add, when it makes fewer than three
    outfits; empty otherwise, so the line is left out."""
    if supply.outfits >= OUTFITS_PER_ROUND:
        return ""
    if supply.outfits:
        plural = "" if supply.outfits == 1 else "s"
        parts = [f"Your wardrobe makes only {supply.outfits} outfit{plural} for today."]
    else:
        parts = ["Your wardrobe makes no outfit for today."]
    if supply.in_wash:
        parts.append(f"{supply.in_wash} of your clothes {_are(supply.in_wash)} in the wash.")
    if not supply.outfits:
        parts.append(OUTFIT_RULE)
    if supply.to_add is not None:
        goal = "three" if supply.outfits else "a first one"
        parts.append(f"Add {items_to_add(supply.to_add)} to get {goal}.")
    return " ".join(parts)


def items_to_add(to_add: ToAdd) -> str:
    """For example: a bottom or a one-piece; 2 tops or 2 bottoms; or, when any clothes will
    do, 2 more pieces of clothing (not accessories)."""
    count = to_add.count
    if set(to_add.categories) == set(WEARABLE):
        if count == 1:
            return "one more piece of clothing (not an accessory)"
        return f"{count} more pieces of clothing (not accessories)"
    words = [
        NOUNS[category][0] if count == 1 else f"{count} {NOUNS[category][1]}"
        for category in to_add.categories
    ]
    return " or ".join([", ".join(words[:-1]), words[-1]]) if len(words) > 1 else words[0]


def wardrobe_count(items: int, washing: int) -> str:
    count = f"{items} item{'' if items == 1 else 's'}."
    if not washing:
        return count
    return f"{count} {washing} {_are(washing)} in the wash."


def _are(count: int) -> str:
    return "is" if count == 1 else "are"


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
