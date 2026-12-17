import pytest

from outfit_planner.adapters.outbound.in_memory import FixedClock, FixedWeather
from outfit_planner.application.errors import NoSuggestionsForDay, UnknownItem, UnknownSuggestion
from outfit_planner.composition import build_in_memory_app
from outfit_planner.domain.outfit import OutfitKey
from outfit_planner.domain.wardrobe import ItemId
from tests.factories import DAY, sample_wardrobe, top, weather


@pytest.fixture
def app():
    return build_in_memory_app(
        weather=FixedWeather(weather()), items=sample_wardrobe(), clock=FixedClock(DAY)
    )


def test_choosing_a_suggestion_records_it_and_shapes_tomorrow(app):
    from datetime import timedelta

    today = app.curate_daily_outfits.execute()
    pick = today.suggestions[1].outfit
    chosen = app.choose_outfit.execute(DAY, pick.key)
    assert chosen.item_ids == pick.item_ids

    tomorrow = app.curate_daily_outfits.execute(DAY + timedelta(days=1))
    assert pick.key not in {s.outfit.key for s in tomorrow.suggestions}


def test_choosing_again_replaces_the_days_choice(app):
    today = app.curate_daily_outfits.execute()
    app.choose_outfit.execute(DAY, today.suggestions[0].outfit.key)
    app.choose_outfit.execute(DAY, today.suggestions[2].outfit.key)
    history = app.choose_outfit.history.list_chosen(before=DAY.replace(year=2027))
    assert [c.item_ids for c in history] == [today.suggestions[2].outfit.item_ids]


def test_cannot_choose_without_suggestions(app):
    with pytest.raises(NoSuggestionsForDay):
        app.choose_outfit.execute(DAY, OutfitKey("a+b+c"))


def test_cannot_choose_an_outfit_that_was_not_suggested(app):
    app.curate_daily_outfits.execute()
    with pytest.raises(UnknownSuggestion):
        app.choose_outfit.execute(DAY, OutfitKey("a+b+c"))


def test_wardrobe_items_can_be_added_and_removed(app):
    app.manage_wardrobe.save_item(top("linen-shirt"))
    assert any(i.id == "linen-shirt" for i in app.manage_wardrobe.list_items())
    app.manage_wardrobe.remove_item(ItemId("linen-shirt"))
    assert all(i.id != "linen-shirt" for i in app.manage_wardrobe.list_items())
    with pytest.raises(UnknownItem):
        app.manage_wardrobe.remove_item(ItemId("linen-shirt"))
