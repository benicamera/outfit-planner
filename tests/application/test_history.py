from datetime import timedelta

from outfit_planner.application.history import GetHistory
from outfit_planner.domain.outfit import Outfit
from outfit_planner.domain.suggestion import DailySuggestion
from outfit_planner.domain.wardrobe import ClothingItem
from tests.builders import DAY, context, ids, wardrobe
from tests.fakes import InMemorySuggestions, InMemoryWardrobe

A = ids("tee", "jeans", "sneakers")
B = ids("sweater", "jeans", "boots")
C = ids("dress", "sneakers")
D = ids("dress", "boots", "coat")


def names(items: list[ClothingItem] | None) -> list[str] | None:
    return None if items is None else [item.details.name for item in items]


def test_the_days_before_are_listed_latest_first_with_what_was_worn() -> None:
    items = InMemoryWardrobe(wardrobe())
    suggestions = InMemorySuggestions()
    for back, worn in [(3, Outfit(A)), (2, None), (1, Outfit(D)), (0, Outfit(B))]:
        day = DailySuggestion.start(context(day=DAY - timedelta(days=back)), [A, B, C])
        suggestions.save(day if worn is None else day.wear(worn))
    coat = items.get_many(ids("coat"))[0]
    items.save(coat.retire())

    history = GetHistory(suggestions, items)(DAY)

    assert [(entry.day, names(entry.worn)) for entry in history] == [
        (DAY - timedelta(days=1), ["dress", "coat", "boots"]),
        (DAY - timedelta(days=2), None),
        (DAY - timedelta(days=3), ["tee", "jeans", "sneakers"]),
    ]


def test_without_saved_days_the_history_is_empty() -> None:
    assert GetHistory(InMemorySuggestions(), InMemoryWardrobe(wardrobe()))(DAY) == []
