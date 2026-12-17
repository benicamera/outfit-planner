"""Hard rules. An outfit that breaks one is offered only if nothing better exists."""

from __future__ import annotations

from outfit_planner.domain.curation.context import CurationContext
from outfit_planner.domain.outfit import Outfit

WARMTH_TOLERANCE = 2.5
"""How far, in warmth steps, an outfit may be from the day's target before it is a violation."""


def violations(outfit: Outfit, context: CurationContext) -> tuple[str, ...]:
    """Human-readable descriptions of every hard rule the outfit breaks for the day."""
    found: list[str] = []

    gap = outfit.warmth - context.target_warmth
    if gap > WARMTH_TOLERANCE:
        found.append("too warm for the weather")
    elif gap < -WARMTH_TOLERANCE:
        found.append("not warm enough for the weather")

    if context.weather.is_rainy:
        outer = outfit.outerwear
        if outer is None or not outer.waterproof:
            found.append("no waterproof outer layer for the rain")

    required = context.required_formality
    if outfit.formality < required:
        strictest = max(context.appointments, key=lambda a: a.dress_code)
        found.append(f"too casual for {strictest.title!r} ({required.name.lower()})")

    return tuple(found)
