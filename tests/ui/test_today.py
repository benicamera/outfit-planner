"""Today in a browser, on a wide screen and on a phone."""

from __future__ import annotations

import re
from datetime import date

import pytest
from playwright.sync_api import Locator, Page, expect

from outfit_planner.adapters.inbound.web.format import long_date, short_date
from tests.ui.conftest import PHONE

pytestmark = pytest.mark.ui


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


def test_a_phone_shows_the_outfits_as_a_feed_of_full_screens(site: str, phone: Page) -> None:
    phone.goto(site)

    expect(phone.locator(".picker")).to_be_hidden()
    expect(phone.get_by_text(short_date(date.today())).first).to_be_visible()
    sections = phone.locator("section.outfit")
    expect(sections).to_have_count(3)
    for number, items in enumerate(outfits(phone), start=1):
        section = sections.nth(number - 1)
        section.scroll_into_view_if_needed()
        expect(section).to_be_in_viewport(ratio=0.95)
        assert (section.bounding_box() or {}).get("height") == PHONE["height"]
        expect(section.get_by_role("heading", name=f"Outfit {number} of 3")).to_be_visible()
        expect(section.locator(".items li")).to_have_text(items)
