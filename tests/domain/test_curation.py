import pytest

from outfit_planner.domain.curation.context import CurationContext
from outfit_planner.domain.curation.curator import (
    MAX_SHORTLIST_APPEARANCES_PER_GARMENT,
    build_shortlist,
)
from outfit_planner.domain.curation.generation import generate_outfits
from outfit_planner.domain.curation.scoring import ScoredOutfit
from outfit_planner.domain.curation.selection import select_diverse
from outfit_planner.domain.errors import IncompleteWardrobe
from outfit_planner.domain.outfit import Outfit
from tests.factories import DAY, bottom, one_piece, outer, sample_wardrobe, shoes, top, weather


def test_generation_covers_every_combination():
    items = [
        top("t1"),
        top("t2"),
        bottom("b"),
        one_piece("d"),
        shoes("s1"),
        shoes("s2"),
        outer("o"),
    ]
    # bases: 2 tops x 1 bottom + 1 dress = 3; x 2 shoes; x (none | coat) = 12
    assert len(list(generate_outfits(items))) == 12


def test_wardrobe_without_shoes_cannot_be_curated():
    with pytest.raises(IncompleteWardrobe):
        build_shortlist([top("t"), bottom("b")], CurationContext(DAY, weather()))


def test_shortlist_puts_rule_abiding_outfits_first_and_limits_repeats():
    # 5 tops x 3 appearances leaves room for 12 outfits without topping up with repeats.
    context = CurationContext(DAY, weather(0, 4, rain=0.9))
    shortlist = build_shortlist(sample_wardrobe(), context, size=12)
    assert len(shortlist) == 12
    flags = [s.is_acceptable for s in shortlist]
    assert flags == sorted(flags, reverse=True)
    garments = [g.id for s in shortlist for g in s.outfit.garments]
    assert max(garments.count(g) for g in garments) <= MAX_SHORTLIST_APPEARANCES_PER_GARMENT


def _scored(outfit: Outfit, score: float, violations: tuple[str, ...] = ()) -> ScoredOutfit:
    return ScoredOutfit(outfit, score, {}, violations)


def test_selection_avoids_near_duplicates():
    a = _scored(Outfit.of(top("t1"), bottom("b1"), shoes("s")), 0.9)
    a_again = _scored(Outfit.of(top("t1"), bottom("b1"), shoes("s"), outer("o")), 0.85)
    b = _scored(Outfit.of(top("t2"), bottom("b2"), shoes("s")), 0.5)
    c = _scored(Outfit.of(top("t3"), bottom("b3"), shoes("s")), 0.4)
    assert select_diverse([a, a_again, b, c], 3) == [a, b, c]


def test_selection_relaxes_diversity_rather_than_return_too_few():
    a = _scored(Outfit.of(top("t1"), bottom("b1"), shoes("s")), 0.9)
    a_coat = _scored(Outfit.of(top("t1"), bottom("b1"), shoes("s"), outer("o")), 0.8)
    assert select_diverse([a, a_coat], 3) == [a, a_coat]


def test_selection_prefers_rule_abiding_outfits_over_the_rankers_order():
    bad = _scored(Outfit.of(top("t1"), bottom("b1"), shoes("s1")), 0.99, ("too cold",))
    good = _scored(Outfit.of(top("t2"), bottom("b2"), shoes("s2")), 0.1)
    similar_good = _scored(Outfit.of(top("t2"), bottom("b2"), shoes("s1")), 0.05)
    assert select_diverse([bad, good, similar_good], 3) == [good, similar_good, bad]


def test_small_wardrobe_tops_up_the_shortlist_with_repeats():
    items = [top("t"), bottom("b1"), bottom("b2"), shoes("s1"), shoes("s2"), outer("o")]
    shortlist = build_shortlist(items, CurationContext(DAY, weather()), size=8)
    assert len(shortlist) == 8
