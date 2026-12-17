from datetime import timedelta

from outfit_planner.domain.curation.taste import TasteProfile
from outfit_planner.domain.history import ChosenOutfit
from outfit_planner.domain.outfit import Outfit
from tests.factories import DAY, bottom, shoes, top

FAVOURITE = Outfit.of(top("fav-top"), bottom("fav-bottom"), shoes("sneakers"))
OTHER = Outfit.of(top("other-top"), bottom("other-bottom"), shoes("boots"))


def chosen(outfit: Outfit, days_ago: int) -> ChosenOutfit:
    return ChosenOutfit(DAY - timedelta(days=days_ago), outfit.item_ids)


def test_no_history_means_neutral_taste_and_fresh_outfits():
    taste = TasteProfile.learn((), DAY)
    assert taste.affinity(FAVOURITE) == 0
    assert taste.staleness(FAVOURITE) == 0


def test_frequently_chosen_outfit_has_higher_affinity():
    history = [chosen(FAVOURITE, d) for d in (20, 30, 40)] + [chosen(OTHER, 25)]
    taste = TasteProfile.learn(history, DAY)
    assert taste.affinity(FAVOURITE) > taste.affinity(OTHER) > 0


def test_recent_choices_count_more_than_old_ones():
    taste = TasteProfile.learn([chosen(FAVOURITE, 10), chosen(OTHER, 100)], DAY)
    assert taste.affinity(FAVOURITE) > taste.affinity(OTHER)


def test_future_and_same_day_choices_are_ignored():
    taste = TasteProfile.learn([chosen(FAVOURITE, 0), chosen(FAVOURITE, -3)], DAY)
    assert taste.affinity(FAVOURITE) == 0


def test_outfit_worn_yesterday_is_stale_and_fades_over_two_weeks():
    assert TasteProfile.learn([chosen(FAVOURITE, 1)], DAY).staleness(FAVOURITE) == 1
    assert 0 < TasteProfile.learn([chosen(FAVOURITE, 10)], DAY).staleness(FAVOURITE) < 0.5
    assert TasteProfile.learn([chosen(FAVOURITE, 15)], DAY).staleness(FAVOURITE) == 0


def test_same_shoes_do_not_make_an_outfit_stale():
    rewear_shoes = Outfit.of(top("new-top"), bottom("new-bottom"), shoes("sneakers"))
    assert TasteProfile.learn([chosen(FAVOURITE, 1)], DAY).staleness(rewear_shoes) == 0


def test_rewearing_one_garment_is_partly_stale():
    same_top = Outfit.of(top("fav-top"), bottom("new-bottom"), shoes("sneakers"))
    assert TasteProfile.learn([chosen(FAVOURITE, 1)], DAY).staleness(same_top) == 0.5
