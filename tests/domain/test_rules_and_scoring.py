import pytest

from outfit_planner.domain.curation.context import CurationContext
from outfit_planner.domain.curation.rules import violations
from outfit_planner.domain.curation.scoring import (
    color_harmony,
    occasion_fit,
    score_outfit,
    weather_fit,
)
from outfit_planner.domain.curation.taste import TasteProfile
from outfit_planner.domain.outfit import Outfit
from outfit_planner.domain.wardrobe import Color, Formality
from tests.factories import DAY, appointment, bottom, outer, shoes, top, weather

SUMMER = Outfit.of(top("tee", warmth=1), bottom("shorts", warmth=1), shoes("sneakers"))


def test_summer_outfit_is_not_warm_enough_in_winter():
    assert violations(SUMMER, CurationContext(DAY, weather(-5, 0))) == (
        "not warm enough for the weather",
    )


def test_parka_is_too_warm_in_summer():
    outfit = Outfit.of(top("t"), bottom("b"), shoes("s"), outer("parka", warmth=5))
    assert "too warm for the weather" in violations(outfit, CurationContext(DAY, weather(25, 30)))


def test_rain_needs_a_waterproof_outer_layer():
    context = CurationContext(DAY, weather(rain=0.8))
    dry = Outfit.of(top("t"), bottom("b"), shoes("s"), outer("rain", waterproof=True, warmth=1))
    assert "no waterproof outer layer for the rain" in violations(SUMMER, context)
    assert violations(dry, context) == ()


def test_underdressed_for_appointment():
    context = CurationContext(DAY, weather(), (appointment("pitch", Formality.BUSINESS),))
    assert violations(SUMMER, context) == ("too casual for 'pitch' (business)",)
    assert occasion_fit(SUMMER, context) == 0


def test_overdressing_costs_a_little():
    suit = Outfit.of(
        top("shirt", formality=Formality.FORMAL),
        bottom("trousers", formality=Formality.FORMAL),
        shoes("oxfords", formality=Formality.FORMAL),
    )
    context = CurationContext(DAY, weather())
    assert occasion_fit(SUMMER, context) == 1
    assert occasion_fit(suit, context) == 0


@pytest.mark.parametrize(
    ("colors", "harmony"),
    [
        ((Color.BLACK, Color.WHITE, Color.DENIM), 1.0),
        ((Color.RED, Color.WHITE, Color.DENIM), 1.0),
        ((Color.RED, Color.GREEN, Color.DENIM), 0.75),
        ((Color.RED, Color.GREEN, Color.YELLOW), 0.4),
    ],
)
def test_color_harmony_drops_with_accent_colors(colors, harmony):
    outfit = Outfit.of(
        top("t", colors=(colors[0],)),
        bottom("b", colors=(colors[1],)),
        shoes("s", colors=(colors[2],)),
    )
    assert color_harmony(outfit) == harmony


def test_wet_shoes_cost_weather_fit_in_rain():
    context = CurationContext(DAY, weather(rain=0.9))
    boots = Outfit.of(top("tee", warmth=1), bottom("shorts", warmth=1), shoes("b", waterproof=True))
    assert weather_fit(SUMMER, context) == pytest.approx(weather_fit(boots, context) * 0.8)


def test_score_is_between_zero_and_one_and_explains_itself():
    context = CurationContext(DAY, weather())
    scored = score_outfit(SUMMER, context, TasteProfile.learn((), DAY))
    assert 0 <= scored.score <= 1
    assert set(scored.breakdown) == {"weather", "occasion", "color", "taste", "variety"}


def test_wearing_an_outfit_yesterday_halves_its_score():
    from datetime import timedelta

    from outfit_planner.domain.history import ChosenOutfit

    context = CurationContext(DAY, weather())
    fresh = score_outfit(SUMMER, context, TasteProfile.learn((), DAY))
    worn = ChosenOutfit(DAY - timedelta(days=1), SUMMER.item_ids)
    stale = score_outfit(SUMMER, context, TasteProfile.learn([worn], DAY))
    # Taste now likes it (+0.25 at full affinity), but staleness halves the total.
    assert stale.breakdown["taste"] == 1
    assert stale.score == pytest.approx((fresh.score + 0.25) * 0.5)
