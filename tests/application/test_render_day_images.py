import logging
from dataclasses import replace
from datetime import timedelta

import pytest

from outfit_planner.domain.errors import DayNotFound
from outfit_planner.domain.outfit import Outfit, OutfitKey, outfit_key
from tests.application.conftest import World, photo_of
from tests.builders import TODAY


def key_of(world: World, outfit: Outfit) -> OutfitKey:
    return outfit_key(world.wardrobe.get_many(outfit.item_ids).values())


def test_renders_an_image_for_each_current_outfit(world: World) -> None:
    day = world.curate_day(TODAY)

    world.render_day_images(TODAY)

    for outfit in day.current_round:
        assert world.get_outfit_image(key_of(world, outfit)) is not None
    assert len(world.generator.requests) == 3


def test_the_generator_gets_every_item_of_the_outfit_with_its_photo(world: World) -> None:
    day = world.curate_day(TODAY)

    world.render_day_images(TODAY)

    rendered = {Outfit(tuple(i.id for i, _ in request)) for request in world.generator.requests}
    assert rendered == set(day.current_round)
    for request in world.generator.requests:
        for item, photo in request:
            assert photo == photo_of(item.id)


def test_rendering_again_renders_nothing_new(world: World) -> None:
    world.curate_day(TODAY)
    world.render_day_images(TODAY)

    world.render_day_images(TODAY)

    assert len(world.generator.requests) == 3


def test_an_outfit_seen_on_another_day_reuses_its_image(world: World) -> None:
    today = world.curate_day(TODAY)
    world.render_day_images(TODAY)
    tomorrow = TODAY + timedelta(days=1)
    world.suggestions.save(replace(today, day=tomorrow))

    world.render_day_images(tomorrow)

    assert len(world.generator.requests) == 3


def test_a_failed_render_is_logged_and_retried_on_the_next_run(
    world: World, caplog: pytest.LogCaptureFixture
) -> None:
    day = world.curate_day(TODAY)
    world.generator.failures = 1

    with caplog.at_level(logging.WARNING):
        world.render_day_images(TODAY)

    keys = [key_of(world, outfit) for outfit in day.current_round]
    assert sum(world.get_outfit_image(key) is None for key in keys) == 1
    assert [r.levelno for r in caplog.records] == [logging.WARNING]

    world.render_day_images(TODAY)

    assert all(world.get_outfit_image(key) is not None for key in keys)
    assert len(world.generator.requests) == 4


def test_a_new_photo_leads_to_a_new_image(world: World) -> None:
    day = world.curate_day(TODAY)
    world.render_day_images(TODAY)
    first = day.current_round[0]
    old_key = key_of(world, first)
    item = world.wardrobe.get_many(first.item_ids)[first.item_ids[0]]
    new_photo = replace(photo_of(item.id), data=b"a better photo")

    revised = world.revise_item(item.id, item.details, new_photo)
    world.render_day_images(TODAY)

    assert key_of(world, first) != old_key
    assert world.get_outfit_image(key_of(world, first)) is not None
    assert (revised, new_photo) in world.generator.requests[-1]


def test_rendering_a_day_never_curated_is_refused(world: World) -> None:
    with pytest.raises(DayNotFound):
        world.render_day_images(TODAY)
