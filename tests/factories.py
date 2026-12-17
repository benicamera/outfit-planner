"""Helpers for building test data."""

from __future__ import annotations

from datetime import date, datetime

from outfit_planner.domain.appointments import Appointment
from outfit_planner.domain.wardrobe import Category, ClothingItem, Color, Formality, ItemId
from outfit_planner.domain.weather import DailyWeather

DAY = date(2026, 12, 17)


def item(
    id: str,
    category: Category,
    warmth: int = 2,
    formality: Formality = Formality.CASUAL,
    waterproof: bool = False,
    colors: tuple[Color, ...] = (Color.BLACK,),
) -> ClothingItem:
    return ClothingItem(
        id=ItemId(id),
        name=id.replace("-", " "),
        category=category,
        warmth=warmth,
        formality=formality,
        waterproof=waterproof,
        colors=frozenset(colors),
    )


def top(id: str, **kw) -> ClothingItem:
    return item(id, Category.TOP, **kw)


def bottom(id: str, **kw) -> ClothingItem:
    return item(id, Category.BOTTOM, **kw)


def one_piece(id: str, **kw) -> ClothingItem:
    return item(id, Category.ONE_PIECE, **kw)


def outer(id: str, **kw) -> ClothingItem:
    return item(id, Category.OUTERWEAR, **kw)


def shoes(id: str, **kw) -> ClothingItem:
    return item(id, Category.SHOES, **kw)


def weather(
    min_c: float = 15, max_c: float = 21, rain: float = 0.0, wind: float = 0.0, day: date = DAY
) -> DailyWeather:
    return DailyWeather(day, min_c, max_c, rain, wind)


def appointment(title: str, dress_code: Formality, day: date = DAY) -> Appointment:
    start = datetime.combine(day, datetime.min.time()).replace(hour=10)
    return Appointment(title, start, start.replace(hour=11), dress_code)


def sample_wardrobe() -> list[ClothingItem]:
    """A small but realistic wardrobe covering hot, cold, wet, casual and business days."""
    F = Formality
    return [
        top("t-shirt-white", warmth=1, colors=(Color.WHITE,)),
        top("t-shirt-red", warmth=1, colors=(Color.RED,)),
        top("oxford-shirt", warmth=2, formality=F.BUSINESS, colors=(Color.BLUE,)),
        top("wool-sweater", warmth=4, formality=F.SMART_CASUAL, colors=(Color.GREY,)),
        top("hoodie", warmth=3, colors=(Color.GREEN,)),
        bottom("shorts", warmth=1, colors=(Color.BEIGE,)),
        bottom("jeans", warmth=2, colors=(Color.DENIM,)),
        bottom("suit-trousers", warmth=3, formality=F.BUSINESS, colors=(Color.NAVY,)),
        bottom("corduroys", warmth=4, formality=F.SMART_CASUAL, colors=(Color.BROWN,)),
        one_piece("summer-dress", warmth=1, formality=F.SMART_CASUAL, colors=(Color.YELLOW,)),
        outer("rain-jacket", warmth=2, waterproof=True, colors=(Color.NAVY,)),
        outer("wool-coat", warmth=4, formality=F.BUSINESS, colors=(Color.BLACK,)),
        outer("down-parka", warmth=5, waterproof=True, colors=(Color.BLACK,)),
        shoes("sneakers", warmth=1, colors=(Color.WHITE,)),
        shoes("leather-shoes", warmth=2, formality=F.BUSINESS, colors=(Color.BROWN,)),
        shoes("winter-boots", warmth=3, formality=F.SMART_CASUAL, waterproof=True),
    ]
