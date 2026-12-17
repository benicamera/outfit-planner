"""Concise test data."""

from collections.abc import Iterable
from datetime import date, datetime

from outfit_planner.domain.context import Appointment, CurationContext, DailyWeather
from outfit_planner.domain.outfit import Outfit
from outfit_planner.domain.suggestion import DailySuggestion
from outfit_planner.domain.wardrobe import (
    Category,
    ClothingItem,
    DressCode,
    ItemDetails,
    ItemId,
    PhotoRef,
)

TODAY = date(2026, 12, 17)


def details(
    name: str = "Grey sweater",
    category: Category = Category.TOP,
    *,
    warmth: int = 3,
    waterproof: bool = False,
    dress_codes: Iterable[DressCode] = (DressCode.CASUAL,),
) -> ItemDetails:
    return ItemDetails(
        name=name,
        description=f"a {name.lower()}",
        category=category,
        colors=("grey",),
        warmth=warmth,
        waterproof=waterproof,
        dress_codes=frozenset(dress_codes),
    )


def item(
    item_id: str,
    category: Category,
    *,
    warmth: int = 3,
    waterproof: bool = False,
    dress_codes: Iterable[DressCode] = (DressCode.CASUAL,),
    retired: bool = False,
    revision: int = 1,
) -> ClothingItem:
    return ClothingItem(
        id=ItemId(item_id),
        revision=revision,
        name=item_id,
        description="",
        category=category,
        colors=("black",),
        warmth=warmth,
        waterproof=waterproof,
        dress_codes=frozenset(dress_codes),
        photo=PhotoRef(f"photo-of-{item_id}"),
        retired=retired,
    )


def outfit(*item_ids: str) -> Outfit:
    return Outfit(tuple(ItemId(i) for i in item_ids))


def weather(min_c: float, max_c: float, *, rain_pct: int = 0) -> DailyWeather:
    return DailyWeather(
        min_temp_c=min_c, max_temp_c=max_c, precipitation_pct=rain_pct, wind_kmh=10, summary=""
    )


def appointment(title: str, dress_code: DressCode | None = None) -> Appointment:
    start = datetime(TODAY.year, TODAY.month, TODAY.day, 10)
    return Appointment(title=title, start=start, end=start, dress_code=dress_code)


def context(
    wardrobe: Iterable[ClothingItem],
    *,
    day: date = TODAY,
    weather: DailyWeather | None = None,
    appointments: Iterable[Appointment] | None = None,
    history: Iterable[DailySuggestion] = (),
) -> CurationContext:
    return CurationContext(
        day=day,
        wardrobe=tuple(wardrobe),
        weather=weather,
        appointments=None if appointments is None else tuple(appointments),
        history=tuple(history),
    )


def past_day(
    day: date, *, offered: Iterable[Outfit] = (), worn: Outfit | None = None
) -> DailySuggestion:
    """A day in the history. Outfits beyond `offered` fill the round with items that
    are not in any wardrobe."""
    fillers = (outfit(f"gone-{day}-{n}") for n in range(3))
    first = (*offered, *fillers)
    return DailySuggestion(
        day=day,
        rounds=((first[0], first[1], first[2]),),
        weather=None,
        appointments=None,
        worn=worn,
    )


def basic_wardrobe() -> list[ClothingItem]:
    """Three tops, two bottoms and two pairs of shoes: twelve casual outfits."""
    return [
        item("tee", Category.TOP),
        item("shirt", Category.TOP),
        item("sweater", Category.TOP),
        item("jeans", Category.BOTTOM),
        item("chinos", Category.BOTTOM),
        item("sneakers", Category.SHOES),
        item("boots", Category.SHOES),
    ]
