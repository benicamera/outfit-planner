"""Today in a browser, on a wide screen and on a phone."""

from __future__ import annotations

import json
import re
from datetime import date
from pathlib import Path

import pytest
from playwright.sync_api import Locator, Page, expect

from outfit_planner.adapters.inbound.web.format import long_date, short_date
from tests.adapters.fake_bfl import API_KEY, running
from tests.ui.conftest import PHONE, picture, serving

pytestmark = pytest.mark.ui

DRAWING = "Your picture is being drawn. It takes a few minutes."


def outfits(page: Page) -> list[list[str]]:
    """The items of each outfit on the page, in order."""
    sections = page.locator("section.outfit").all()
    return [section.locator(".items li").all_text_contents() for section in sections]


def shown(page: Page) -> Locator:
    """The outfit a wide screen shows."""
    return page.locator("section[data-shown]")


def test_a_wide_screen_shows_one_outfit_and_picks_the_others(site: str, desktop: Page) -> None:
    desktop.goto(site)

    expect(desktop.get_by_role("heading", level=1)).to_have_text(long_date(date.today()))
    weather = "Weather is unavailable, so these outfits ignore the forecast."
    expect(desktop.get_by_text(weather)).to_be_visible()
    expect(desktop.get_by_role("link", name=re.compile(r"^Show outfit \d$"))).to_have_count(3)
    first, second, _ = outfits(desktop)
    expect(shown(desktop).get_by_role("heading", name="Outfit 1 of 3")).to_be_visible()
    expect(shown(desktop).locator(".items li")).to_have_text(first)
    expect(shown(desktop).get_by_text("Pictures need a BFL API key.")).to_be_visible()

    desktop.get_by_role("link", name="Show outfit 2").click()

    expect(shown(desktop).get_by_role("heading", name="Outfit 2 of 3")).to_be_visible()
    expect(desktop.get_by_role("heading", name="Outfit 1 of 3")).to_be_hidden()
    expect(shown(desktop).locator(".items li")).to_have_text(second)


def test_a_phone_shows_the_outfits_side_by_side_as_full_screens(site: str, phone: Page) -> None:
    phone.goto(site)

    expect(phone.locator(".picker")).to_be_hidden()
    expect(phone.get_by_text(short_date(date.today())).first).to_be_visible()
    sections = phone.locator("section.outfit")
    expect(sections).to_have_count(3)
    boxes = [section.bounding_box() or {} for section in sections.all()]
    assert [box.get("y") for box in boxes] == [0, 0, 0]
    assert [box.get("x") for box in boxes] == [0, PHONE["width"], 2 * PHONE["width"]]
    for number, items in enumerate(outfits(phone), start=1):
        section = sections.nth(number - 1)
        section.scroll_into_view_if_needed()
        expect(section).to_be_in_viewport(ratio=0.95)
        assert (section.bounding_box() or {}).get("height") == PHONE["height"]
        expect(section.get_by_role("heading", name=f"Outfit {number} of 3")).to_be_visible()
        expect(section.locator(".items li")).to_have_text(items)
        expect(section.get_by_role("button", name="Wear this")).to_be_visible()


def test_swiping_moves_only_what_changes_between_outfits(site: str, phone: Page) -> None:
    phone.goto(site)
    stay = [
        phone.get_by_role("link", name="Wardrobe"),
        phone.get_by_role("link", name="Wore other"),
    ]
    before = [box.bounding_box() for box in stay]

    phone.locator("#outfit-2").scroll_into_view_if_needed()

    assert [box.bounding_box() for box in stay] == before
    for box in stay:
        expect(box).to_be_in_viewport()


def test_wearing_an_outfit_marks_it_and_ends_new_outfits(site: str, desktop: Page) -> None:
    desktop.goto(site)
    desktop.get_by_role("link", name="Show outfit 2").click()

    desktop.get_by_role("button", name="Wear this").click()

    expect(desktop.get_by_role("heading", name="Outfit 2 of 3")).to_be_visible()
    expect(desktop.get_by_text("Worn today")).to_be_visible()
    expect(desktop.get_by_role("button", name="Wear this")).to_have_count(0)
    expect(desktop.get_by_role("link", name="Show outfit 2, worn today")).to_be_visible()
    expect(desktop.get_by_role("button", name="Show three new outfits")).to_be_disabled()
    expect(desktop.get_by_text("New outfits are available until you wear one.")).to_be_visible()


def test_wearing_an_outfit_on_a_phone_keeps_it_on_screen(site: str, phone: Page) -> None:
    phone.goto(site)
    second = phone.locator("#outfit-2")
    second.scroll_into_view_if_needed()

    second.get_by_role("button", name="Wear this").click()

    expect(second.get_by_text("Worn today")).to_be_in_viewport()
    expect(phone.locator(".stay").get_by_role("button", name="New outfits")).to_be_disabled()


def test_three_new_outfits_replace_the_ones_shown(site: str, desktop: Page) -> None:
    desktop.goto(site)
    before = outfits(desktop)

    desktop.get_by_role("button", name="Show three new outfits").click()

    expect(desktop.get_by_role("link", name="Show earlier outfits (3)")).to_be_visible()
    after = outfits(desktop)
    assert len(after) == 3
    assert not {tuple(items) for items in after} & {tuple(items) for items in before}
    desktop.get_by_role("link", name="Show earlier outfits (3)").click()
    for items in before:
        expect(desktop.get_by_text(", ".join(items), exact=True)).to_be_visible()


def test_a_picture_being_drawn_appears_once_it_is_stored(data: Path, desktop: Page) -> None:
    with running() as bfl:
        bfl.statuses = ["Ready"]
        bfl.image = picture(7, ".jpg")
        (data / "settings.json").write_text(json.dumps({"imaging": {"endpoint": bfl.base_url}}))
        with serving(data, BFL_API_KEY=API_KEY, no_proxy="*") as site:
            desktop.clock.install()
            desktop.goto(site)
            expect(shown(desktop).get_by_text(DRAWING)).to_be_visible()

            desktop.clock.run_for(10_000)

            drawn = desktop.get_by_role("img", name=re.compile(r"^Outfit 1: "))
            expect(drawn).to_be_visible()
            expect(desktop.get_by_text(DRAWING)).to_have_count(0)
            assert drawn.evaluate("img => img.decode().then(() => img.naturalWidth)") == 32
            assert len(bfl.submitted) == 3


def test_an_outfit_that_was_not_suggested_is_recorded(site: str, desktop: Page) -> None:
    desktop.goto(site)
    desktop.get_by_role("link", name="I wore something else").click()

    desktop.get_by_label("Top", exact=True).select_option(label="Grey sweater")
    desktop.get_by_label("Bottom", exact=True).select_option(label="Dark jeans")
    desktop.get_by_label("Shoes", exact=True).select_option(label="Leather boots")
    desktop.get_by_label("Red scarf", exact=True).check()
    desktop.get_by_role("button", name="Save what I wore").click()

    worn = "You wore something else today: Grey sweater, Dark jeans, Leather boots, Red scarf."
    expect(shown(desktop).get_by_text(worn)).to_be_visible()
    expect(desktop.get_by_role("button", name="Show three new outfits")).to_be_disabled()
