"""The settings page in a browser: saving a setting and a secret, the check of a typed BFL
key, and a refused form."""

from __future__ import annotations

from collections.abc import Iterator
from pathlib import Path

import pytest
from playwright.sync_api import Page, expect

from outfit_planner.adapters.outbound.imaging.bfl_flux import BflSettings
from outfit_planner.config import Settings, load_settings, save_settings
from tests.adapters.fake_bfl import API_KEY, FakeBfl, running
from tests.ui.conftest import serving

pytestmark = pytest.mark.ui

KEY = "bfl-secret-key-123"


@pytest.fixture
def bfl(data: Path) -> Iterator[FakeBfl]:
    """A stand-in for BFL that the settings send a typed key to."""
    with running() as fake:
        save_settings(data / "settings.json", Settings(imaging=BflSettings(endpoint=fake.base_url)))
        yield fake


@pytest.fixture
def site(data: Path, bfl: FakeBfl) -> Iterator[str]:
    with serving(data, no_proxy="*") as address:
        yield address


def test_settings_and_secrets_are_saved_from_the_page(
    site: str, data: Path, desktop: Page, bfl: FakeBfl
) -> None:
    desktop.goto(site)
    desktop.get_by_role("link", name="Settings").click()
    desktop.get_by_label("Latitude").fill("52.52")
    desktop.get_by_label("Longitude").fill("13.41")
    desktop.get_by_label("Time zone").fill("Europe/Berlin")
    desktop.get_by_label("BFL API key").fill(API_KEY)

    desktop.get_by_role("button", name="Save settings").click()

    expect(desktop.get_by_text("Saved your settings.")).to_be_visible()
    expect(desktop.get_by_text("BFL accepted the API key.")).to_be_visible()
    expect(desktop.get_by_label("Time zone")).to_have_value("Europe/Berlin")
    expect(desktop.get_by_label("BFL API key")).to_have_value("")
    expect(desktop.get_by_text("Currently saved in the data folder.")).to_be_visible()
    assert load_settings(data / "settings.json").location is not None
    assert (data / "bfl_api_key").read_text().strip() == API_KEY
    assert API_KEY not in desktop.content()
    assert bfl.submitted == []


def test_a_key_bfl_refuses_is_saved_and_the_page_says_so(
    site: str, data: Path, phone: Page
) -> None:
    phone.goto(f"{site}/settings")
    phone.get_by_label("BFL API key").fill(KEY)

    phone.get_by_role("button", name="Save settings").click()

    expect(phone.get_by_text("Saved your settings.")).to_be_visible()
    expect(phone.get_by_text("BFL refused the API key")).to_be_visible()
    assert (data / "bfl_api_key").read_text().strip() == KEY


def test_trying_outfits_on_the_users_photo_can_be_turned_off(
    site: str, data: Path, phone: Page
) -> None:
    phone.goto(f"{site}/settings")
    phone.get_by_text("Pictures", exact=True).click()
    try_on = phone.get_by_label("Try outfits on your own photo")
    expect(try_on).to_be_checked()
    expect(phone.get_by_text("A full-body photo works best.")).to_be_visible()
    try_on.uncheck()

    phone.get_by_role("button", name="Save settings").click()

    expect(phone.get_by_text("Saved your settings.")).to_be_visible()
    assert not load_settings(data / "settings.json").imaging.try_on
    phone.get_by_text("Pictures", exact=True).click()
    expect(try_on).not_to_be_checked()


def test_a_refused_form_says_why_and_keeps_what_was_typed(site: str, desktop: Page) -> None:
    desktop.goto(f"{site}/settings")
    desktop.get_by_text("Curation").click()
    desktop.get_by_label("Rain counts from (%)").fill("150")

    desktop.get_by_role("button", name="Save settings").click()

    expect(desktop.get_by_role("alert")).to_contain_text("Rain counts from (%) is a percentage")
    expect(desktop.get_by_label("Rain counts from (%)")).to_have_value("150")
