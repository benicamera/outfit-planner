from datetime import timedelta

import pytest

from outfit_planner.adapters.outbound.in_memory import (
    FixedClock,
    FixedWeather,
    InMemoryAppointments,
    InMemoryOutfitHistory,
    InMemorySuggestions,
    InMemoryWardrobe,
    PlaceholderImageGenerator,
)
from outfit_planner.adapters.outbound.score_ranker import ScoreRanker
from outfit_planner.application.curate_daily_outfits import CurateDailyOutfits
from outfit_planner.application.errors import RankerContractViolated
from outfit_planner.application.ports import ImageGenerationFailed
from outfit_planner.domain.curation.scoring import ScoredOutfit
from outfit_planner.domain.history import ChosenOutfit
from outfit_planner.domain.outfit import Outfit
from outfit_planner.domain.wardrobe import Formality
from tests.factories import DAY, appointment, bottom, sample_wardrobe, shoes, top, weather


def make_use_case(weather_=None, appointments=(), history=(), items=None, ranker=None, images=None):
    return CurateDailyOutfits(
        wardrobe=InMemoryWardrobe(sample_wardrobe() if items is None else items),
        history=InMemoryOutfitHistory(history),
        suggestions=InMemorySuggestions(),
        weather=FixedWeather(weather_ or weather()),
        appointments=InMemoryAppointments(appointments),
        ranker=ranker or ScoreRanker(),
        images=images or PlaceholderImageGenerator(),
        clock=FixedClock(DAY),
    )


def names(outfit: Outfit) -> set[str]:
    return {str(i) for i in outfit.item_ids}


def test_three_distinct_rendered_outfits_for_today():
    daily = make_use_case().execute()
    assert daily.day == DAY
    assert len(daily.suggestions) == 3
    assert len({s.outfit.key for s in daily.suggestions}) == 3
    assert all(s.image and s.image.uri.startswith("placeholder://") for s in daily.suggestions)
    assert all(not s.compromises for s in daily.suggestions)


def test_cold_rainy_day_brings_waterproof_layers():
    daily = make_use_case(weather(-2, 3, rain=0.9)).execute()
    for suggestion in daily.suggestions:
        assert suggestion.outfit.outerwear is not None
        assert suggestion.outfit.outerwear.waterproof
        assert "shorts" not in names(suggestion.outfit)


def test_hot_day_leaves_the_coat_at_home():
    daily = make_use_case(weather(26, 33)).execute()
    assert all(s.outfit.outerwear is None for s in daily.suggestions)


def test_business_appointment_gets_business_outfits():
    daily = make_use_case(appointments=[appointment("client pitch", Formality.BUSINESS)]).execute()
    for suggestion in daily.suggestions:
        assert suggestion.outfit.formality >= Formality.BUSINESS or suggestion.compromises


def test_yesterdays_outfit_is_not_suggested_again():
    first = make_use_case().execute().suggestions[0].outfit
    yesterday = ChosenOutfit(DAY - timedelta(days=1), first.item_ids)
    daily = make_use_case(history=[yesterday]).execute()
    assert first.key not in {s.outfit.key for s in daily.suggestions}


def test_suggestions_are_curated_once_per_day():
    use_case = make_use_case()
    assert use_case.execute() is use_case.execute()


def test_tiny_wardrobe_still_suggests_what_it_can_and_says_what_is_wrong():
    daily = make_use_case(
        weather(-5, 0),
        items=[top("tee", warmth=1), bottom("shorts", warmth=1), shoes("sandals", warmth=1)],
    ).execute()
    assert len(daily.suggestions) == 1
    assert daily.suggestions[0].compromises == ("not warm enough for the weather",)


def test_failed_image_generation_keeps_the_suggestion_without_an_image():
    class Broken:
        def generate(self, outfit, context):
            raise ImageGenerationFailed("model offline")

    daily = make_use_case(images=Broken()).execute()
    assert len(daily.suggestions) == 3
    assert all(s.image is None for s in daily.suggestions)


def test_ranker_order_is_respected_and_dropped_candidates_stay_as_fallback():
    class ReverseFirstOnly:
        def rank(self, candidates, context):
            return [candidates[-1]]

    seen: list[ScoredOutfit] = []

    class Spy(ReverseFirstOnly):
        def rank(self, candidates, context):
            seen.extend(candidates)
            return super().rank(candidates, context)

    daily = make_use_case(ranker=Spy()).execute()
    assert daily.suggestions[0].outfit.key == seen[-1].outfit.key
    assert len(daily.suggestions) == 3


def test_ranker_may_not_invent_outfits():
    stranger = ScoredOutfit(Outfit.of(top("x"), bottom("y"), shoes("z")), 1.0)

    class Inventive:
        def rank(self, candidates, context):
            return [stranger]

    with pytest.raises(RankerContractViolated):
        make_use_case(ranker=Inventive()).execute()
