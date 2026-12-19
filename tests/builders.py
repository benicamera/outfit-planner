from __future__ import annotations

import struct
import zlib
from collections.abc import Iterable
from datetime import date, datetime

from outfit_planner.domain.context import Appointment, CurationContext, DailyWeather
from outfit_planner.domain.suggestion import DailySuggestion
from outfit_planner.domain.wardrobe import (
    Category,
    ClothingItem,
    DressCode,
    ItemDetails,
    ItemId,
    PhotoRef,
    WashCycle,
)

DAY = date(2026, 12, 17)
EVERY_CODE = frozenset(DressCode)


def details(
    name: str = "item",
    category: Category = Category.TOP,
    warmth: int = 3,
    codes: Iterable[DressCode] = EVERY_CODE,
    waterproof: bool = False,
    wash: WashCycle | None = None,
) -> ItemDetails:
    return ItemDetails(name, category, warmth, frozenset(codes), waterproof=waterproof, wash=wash)


def item(
    item_id: str,
    category: Category,
    warmth: int = 3,
    codes: Iterable[DressCode] = EVERY_CODE,
    waterproof: bool = False,
    retired: bool = False,
    wash: WashCycle | None = None,
) -> ClothingItem:
    return ClothingItem(
        ItemId(item_id),
        details(item_id, category, warmth, codes, waterproof, wash),
        PhotoRef(f"photo-{item_id}"),
        retired=retired,
    )


def ids(*names: str) -> tuple[ItemId, ...]:
    return tuple(sorted(ItemId(name) for name in names))


def wardrobe() -> list[ClothingItem]:
    """Two tops, two bottoms, a dress, two shoes, a coat: 2*2*2*2 + 1*2*2 = 20 outfits."""
    return [
        item("tee", Category.TOP, warmth=1),
        item("sweater", Category.TOP, warmth=4),
        item("shorts", Category.BOTTOM, warmth=1),
        item("jeans", Category.BOTTOM, warmth=3),
        item("dress", Category.ONE_PIECE, warmth=2),
        item("sneakers", Category.SHOES, warmth=2),
        item("boots", Category.SHOES, warmth=4, waterproof=True),
        item("coat", Category.OUTERWEAR, warmth=4, waterproof=True),
    ]


def weather(min_c: float, max_c: float, rain: int = 0) -> DailyWeather:
    return DailyWeather(min_c, max_c, rain, wind_speed_kmh=10)


def appointment(title: str, dress_code: DressCode | None = None) -> Appointment:
    return Appointment(
        title, datetime(2026, 12, 17, 9), datetime(2026, 12, 17, 10), None, dress_code
    )


def context(
    items: Iterable[ClothingItem] | None = None,
    weather: DailyWeather | None = None,
    appointments: Iterable[Appointment] | None = None,
    history: Iterable[DailySuggestion] = (),
    day: date = DAY,
) -> CurationContext:
    return CurationContext(
        day=day,
        wardrobe=tuple(wardrobe() if items is None else items),
        weather=weather,
        appointments=None if appointments is None else tuple(appointments),
        history=tuple(history),
    )


def oversized_png(width: int = 10_000, height: int = 10_000) -> bytes:
    """A PNG whose header claims `width` x `height` pixels, as a decompression bomb's does. It
    holds almost no pixels, so only a decoder that trusts the header allocates them all."""
    header = struct.pack(">IIBBBBB", width, height, 8, 2, 0, 0, 0)
    chunks = [(b"IHDR", header), (b"IDAT", zlib.compress(bytes(width * 3 + 1))), (b"IEND", b"")]
    return b"\x89PNG\r\n\x1a\n" + b"".join(
        struct.pack(">I", len(data)) + kind + data + struct.pack(">I", zlib.crc32(kind + data))
        for kind, data in chunks
    )
