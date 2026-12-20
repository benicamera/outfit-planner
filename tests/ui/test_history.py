"""Other days in a browser: History in the menu, a past day's page, and opening a date."""

from __future__ import annotations

import dataclasses
from datetime import date, timedelta
from pathlib import Path

import pytest
from playwright.sync_api import Page, expect

from outfit_planner.adapters.inbound.web.format import day_title
from outfit_planner.bootstrap import build_app
from tests.fakes import FixedClock
from tests.ui.test_today import shown, undo

pytestmark = pytest.mark.ui

TODAY = date.today()
YESTERDAY = TODAY - timedelta(days=1)


def lived(data: Path, day: date, wore: int) -> None:
    """Curates `day` as it was curated when it was today, and wears outfit `wore` of it."""
    app = build_app(data)
    dataclasses.replace(app.curate_day, clock=FixedClock(day))(day)
    app.choose_outfit(day, wore - 1)


def test_history_opens_a_past_day_whose_choice_can_be_changed(
    site: str, data: Path, desktop: Page
) -> None:
    lived(data, YESTERDAY, wore=1)
    desktop.goto(site)
    desktop.get_by_role("navigation", name="Main").get_by_role("link", name="History").click()

    desktop.get_by_role("link", name=day_title(YESTERDAY, TODAY)).click()

    expect(desktop.get_by_role("heading", level=1)).to_have_text(day_title(YESTERDAY, TODAY))
    expect(shown(desktop).get_by_text("Worn yesterday")).to_be_visible()
    expect(desktop.get_by_role("button", name="Show three new outfits")).to_have_count(0)
    desktop.get_by_role("link", name="Show outfit 2").click()
    shown(desktop).get_by_role("button", name="I wore this").click()
    expect(desktop.get_by_text("You wore outfit 2 yesterday.")).to_be_visible()
    expect(shown(desktop).get_by_text("Worn yesterday")).to_be_visible()
    expect(shown(desktop).get_by_role("heading", name="Outfit 2 of 3")).to_be_visible()

    undo(desktop).click()

    expect(desktop.get_by_text("Nothing is marked as worn yesterday.")).to_be_visible()
    expect(shown(desktop).get_by_role("button", name="I wore this")).to_be_visible()


def test_on_a_phone_a_past_day_offers_today_and_history_and_no_new_outfits(
    site: str, data: Path, phone: Page
) -> None:
    lived(data, YESTERDAY, wore=1)
    phone.goto(f"{site}/day/{YESTERDAY}")
    stay = phone.locator(".stay")

    expect(phone.locator("#outfit-1").get_by_text("Worn yesterday")).to_be_visible()
    expect(stay.get_by_role("button", name="New outfits")).to_have_count(0)
    expect(stay.get_by_role("link", name="Wore other")).to_be_visible()
    expect(stay.get_by_role("link", name="Today")).to_be_visible()
    stay.get_by_role("link", name="History").click()

    expect(phone.get_by_role("heading", name="History")).to_be_visible()


def test_the_date_field_opens_the_day_it_names(site: str, phone: Page) -> None:
    long_ago = date(2020, 6, 1)
    phone.goto(f"{site}/history")
    expect(phone.get_by_text("No past days yet.")).to_be_visible()

    phone.get_by_label("Open a day").fill(long_ago.isoformat())
    phone.get_by_role("button", name="Open").click()

    expect(phone).to_have_url(f"{site}/day/{long_ago}")
    expect(phone.get_by_role("heading", level=1)).to_have_text(day_title(long_ago, TODAY))
    expect(phone.get_by_text("This day has no outfits.", exact=False)).to_be_visible()
