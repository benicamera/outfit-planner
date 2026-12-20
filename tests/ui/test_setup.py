"""The setup of a new data folder in a browser, and the city search on the Settings page."""

from __future__ import annotations

import re
from collections.abc import Iterator
from dataclasses import replace
from pathlib import Path

import pytest
from playwright.sync_api import Page, expect

from outfit_planner.adapters.outbound.imaging.bfl_flux import BflSettings
from outfit_planner.bootstrap import PLACES_URL_VARIABLE
from outfit_planner.config import Location, Settings, load_settings, save_settings
from tests.adapters.fake_bfl import API_KEY
from tests.adapters.fake_bfl import running as running_bfl
from tests.adapters.fake_geocoding import FakeGeocoding, running
from tests.ui.conftest import serving

pytestmark = pytest.mark.ui


@pytest.fixture
def geocoding() -> Iterator[FakeGeocoding]:
    with running() as fake:
        yield fake


@pytest.fixture
def new(tmp_path: Path) -> Path:
    """A data folder with nothing in it yet."""
    return tmp_path / "new"


def _serving(data: Path, geocoding: FakeGeocoding) -> Iterator[str]:
    with serving(data, no_proxy="*", **{PLACES_URL_VARIABLE: geocoding.search_url}) as address:
        yield address


@pytest.fixture
def first_run(new: Path, geocoding: FakeGeocoding) -> Iterator[str]:
    yield from _serving(new, geocoding)


@pytest.fixture
def site(data: Path, geocoding: FakeGeocoding) -> Iterator[str]:
    yield from _serving(data, geocoding)


def test_a_new_data_folder_is_set_up_step_by_step(first_run: str, new: Path, desktop: Page) -> None:
    desktop.goto(first_run)
    expect(desktop.get_by_role("heading", name="Where are you?")).to_be_visible()

    desktop.get_by_label("City").fill("Berlin")
    desktop.get_by_role("button", name="Find").click()
    desktop.get_by_role("button", name=re.compile(r"^Berlin Germany")).click()

    expect(desktop.get_by_text("Your place is now Berlin, Germany.")).to_be_visible()
    expect(desktop.get_by_role("heading", name="Pictures of your outfits")).to_be_visible()
    expect(desktop.get_by_role("link", name="get one from BFL")).to_have_attribute(
        "href", "https://dashboard.bfl.ai/get-started"
    )
    assert load_settings(new / "settings.json").location == Location(
        52.52437, 13.41053, "Europe/Berlin"
    )

    desktop.get_by_role("link", name="Skip for now").click()
    expect(desktop.get_by_role("heading", name="Add your clothes")).to_be_visible()
    desktop.get_by_role("link", name="Add your first item").click()
    expect(desktop.get_by_role("heading", name="Add an item")).to_be_visible()


def test_on_a_phone_the_setup_finds_the_city_and_checks_the_key(
    first_run: str, new: Path, phone: Page
) -> None:
    phone.goto(first_run)
    phone.get_by_label("City").fill("Paris")
    phone.get_by_label("City").press("Enter")
    phone.get_by_role("button", name=re.compile(r"^Paris Texas")).click()
    expect(phone.get_by_role("heading", name="Pictures of your outfits")).to_be_visible()

    with running_bfl() as bfl:
        settings = load_settings(new / "settings.json")
        imaging = BflSettings(endpoint=bfl.base_url)
        save_settings(new / "settings.json", replace(settings, imaging=imaging))
        phone.get_by_label("BFL API key").fill(API_KEY)
        phone.get_by_role("button", name="Save the key").click()

        expect(phone.get_by_text("BFL accepted the API key.")).to_be_visible()
    expect(phone.get_by_role("heading", name="Add your clothes")).to_be_visible()
    assert (new / "bfl_api_key").read_text().strip() == API_KEY


def test_a_city_search_that_fails_says_why_and_can_be_skipped(
    first_run: str, new: Path, geocoding: FakeGeocoding, desktop: Page
) -> None:
    geocoding.status = 503
    geocoding.reason = "Service Unavailable"
    desktop.goto(first_run)
    desktop.get_by_label("City").fill("Berlin")
    desktop.get_by_role("button", name="Find").click()

    expect(desktop.get_by_role("alert")).to_have_text(
        "The city search failed: Open-Meteo answered 503: Service Unavailable."
    )
    desktop.get_by_role("button", name="Skip, curate without the weather").click()
    expect(desktop.get_by_role("heading", name="Pictures of your outfits")).to_be_visible()
    assert load_settings(new / "settings.json") == Settings()


def test_the_settings_page_finds_the_city_by_its_name(site: str, data: Path, desktop: Page) -> None:
    desktop.goto(f"{site}/settings")
    desktop.get_by_label("City").fill("Atlantis")
    desktop.get_by_label("City").press("Enter")
    expect(desktop.get_by_text("No place called “Atlantis” was found.")).to_be_visible()

    desktop.get_by_label("City").fill("Paris")
    desktop.get_by_role("button", name="Find").click()
    desktop.get_by_role("button", name=re.compile(r"^Paris Île-de-France")).click()

    expect(desktop.get_by_text("Your place is now Paris, Île-de-France, France.")).to_be_visible()
    expect(desktop.get_by_label("Latitude")).to_have_value("48.85341")
    expect(desktop.get_by_label("Time zone")).to_have_value("Europe/Paris")
    assert load_settings(data / "settings.json").location == Location(
        48.85341, 2.3488, "Europe/Paris"
    )
