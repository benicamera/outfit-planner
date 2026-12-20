"""The setup of a new data folder (its place, an optional BFL key, its first clothes) and the
city search on the Settings page."""

from collections.abc import Iterator
from dataclasses import replace
from pathlib import Path

import cv2
import numpy as np
import pytest
from flask.testing import FlaskClient
from werkzeug.test import TestResponse

from outfit_planner.adapters.inbound.web.app import create_app
from outfit_planner.adapters.outbound.imaging.bfl_flux import BflSettings
from outfit_planner.application.ports import Image
from outfit_planner.bootstrap import PLACES_URL_VARIABLE, build_app
from outfit_planner.config import Location, Settings, load_settings, save_settings
from outfit_planner.domain.curation import CurationSettings
from outfit_planner.domain.wardrobe import Category, DressCode, ItemDetails
from tests.adapters.fake_bfl import API_KEY, FakeBfl
from tests.adapters.fake_bfl import running as running_bfl
from tests.adapters.fake_geocoding import FakeGeocoding, running
from tests.adapters.test_web import WARDROBE, text

SAME_SITE = {"Origin": "http://localhost"}
BERLIN = {
    "latitude": "52.52437",
    "longitude": "13.41053",
    "timezone": "Europe/Berlin",
    "label": "Berlin, Germany",
}
"""The form of the first place found for "Berlin"."""


@pytest.fixture
def geocoding(monkeypatch: pytest.MonkeyPatch) -> Iterator[FakeGeocoding]:
    """A stand-in for Open-Meteo's geocoding API that the app's city search asks."""
    monkeypatch.setenv("no_proxy", "*")
    with running() as fake:
        monkeypatch.setenv(PLACES_URL_VARIABLE, fake.search_url)
        yield fake


@pytest.fixture
def data(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Path:
    """A new data folder: nothing in it yet."""
    monkeypatch.delenv("BFL_API_KEY", raising=False)
    return tmp_path / "data"


@pytest.fixture
def client(data: Path, geocoding: FakeGeocoding) -> FlaskClient:
    return create_app(data).test_client()


def _page(client: FlaskClient, url: str) -> str:
    response = client.get(url)
    assert response.status_code == 200
    return text(response.get_data(as_text=True))


def _post(client: FlaskClient, url: str, form: dict[str, str] | None = None) -> TestResponse:
    return client.post(url, data=form or {}, headers=SAME_SITE)


def _photo(shade: int) -> Image:
    ok, data = cv2.imencode(".png", np.full((8, 8, 3), shade * 16, dtype=np.uint8))
    assert ok
    return Image(data.tobytes(), "image/png")


def _add_wardrobe(data: Path) -> None:
    app = build_app(data)
    for number, (name, category, warmth, dry) in enumerate(WARDROBE):
        details = ItemDetails(name, category, warmth, frozenset({DressCode.CASUAL}), waterproof=dry)
        app.add_item(details, _photo(number))


def test_a_new_data_folder_opens_on_the_setup_which_asks_where_you_are(
    client: FlaskClient,
) -> None:
    response = client.get("/")

    assert response.status_code == 302
    assert response.location == "/setup"
    page = _page(client, "/setup")
    assert "Where are you?" in page
    assert "Your city Pictures Clothes" in page


def test_the_city_search_lists_the_places_found_by_english_name(
    client: FlaskClient, geocoding: FakeGeocoding
) -> None:
    page = _page(client, "/setup?city=Berlin")

    assert "Berlin Germany · Europe/Berlin" in page
    assert "Berlin New Hampshire, United States · America/New_York" in page
    assert "Paris" not in page
    assert geocoding.queries[-1]["name"] == "Berlin"
    assert geocoding.queries[-1]["language"] == "en"


def test_choosing_a_place_saves_it_and_goes_on_to_the_pictures(
    client: FlaskClient, data: Path
) -> None:
    response = _post(client, "/setup/place", BERLIN)

    assert response.location == "/setup/pictures"
    assert load_settings(data / "settings.json").location == Location(
        52.52437, 13.41053, "Europe/Berlin"
    )
    page = _page(client, response.location)
    assert "Your place is now Berlin, Germany." in page
    assert "Pictures of your outfits" in page
    assert "get one from BFL" in page
    assert "US$0.08 to 0.11" in page


def test_skipping_the_place_saves_the_settings_without_one(client: FlaskClient, data: Path) -> None:
    response = _post(client, "/setup/skip")

    assert response.location == "/setup/pictures"
    assert load_settings(data / "settings.json") == Settings()
    assert client.get("/").location == "/setup"
    assert "Add your clothes" in _page(client, "/setup")


def test_a_key_given_in_the_setup_is_checked_with_bfl_and_saved(
    client: FlaskClient, data: Path
) -> None:
    _post(client, "/setup/place", BERLIN)
    with running_bfl() as bfl:
        _point_at(data, bfl)

        response = _post(client, "/setup/pictures", {"bfl_api_key": API_KEY})

    assert response.location == "/setup"
    assert (data / "bfl_api_key").read_text().strip() == API_KEY
    page = _page(client, response.location)
    assert "Saved your BFL API key." in page
    assert "BFL accepted the API key." in page
    assert "Add your clothes" in page
    assert API_KEY not in page


def test_a_key_that_is_already_set_needs_no_typing(
    client: FlaskClient, data: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setenv("BFL_API_KEY", API_KEY)
    _post(client, "/setup/skip")

    page = _page(client, "/setup/pictures")

    assert "Your BFL API key is set by the environment." in page
    assert "Continue" in page
    assert API_KEY not in page


def test_once_there_are_clothes_the_setup_gives_way_to_today(
    client: FlaskClient, data: Path
) -> None:
    _post(client, "/setup/place", BERLIN)
    _add_wardrobe(data)

    assert client.get("/setup").location == "/"
    assert client.get("/").status_code == 200


def test_a_wardrobe_without_settings_asks_only_for_the_place(
    client: FlaskClient, data: Path
) -> None:
    _add_wardrobe(data)

    assert "Where are you?" in _page(client, "/setup")
    _post(client, "/setup/place", BERLIN)
    assert client.get("/setup").location == "/"


def test_a_search_that_finds_nothing_says_so(client: FlaskClient) -> None:
    page = _page(client, "/setup?city=Atlantis")

    assert "No place called “Atlantis” was found." in page


def test_a_failed_search_says_why_and_the_setup_can_be_skipped(
    client: FlaskClient, geocoding: FakeGeocoding
) -> None:
    geocoding.status = 500
    geocoding.reason = "Internal Server Error"

    page = _page(client, "/setup?city=Berlin")

    assert "The city search failed: Open-Meteo answered 500: Internal Server Error." in page
    assert "Skip, curate without the weather" in page


def test_a_place_with_an_unknown_time_zone_is_refused_and_saves_nothing(
    client: FlaskClient, data: Path
) -> None:
    response = _post(client, "/setup/place", BERLIN | {"timezone": "Mars/Base"})

    assert response.location == "/setup"
    assert not (data / "settings.json").exists()
    assert "Unknown time zone: 'Mars/Base'." in _page(client, response.location)


def test_a_place_sent_from_another_site_is_refused(client: FlaskClient, data: Path) -> None:
    response = client.post("/setup/place", data=BERLIN, headers={"Origin": "http://evil.example"})

    assert response.status_code == 403
    assert not (data / "settings.json").exists()


def test_the_settings_page_finds_a_city_and_keeps_the_other_settings(
    client: FlaskClient, data: Path
) -> None:
    custom = Settings(CurationSettings(rain_probability=30))
    save_settings(data / "settings.json", custom)
    assert "City" in _page(client, "/settings")

    page = _page(client, "/settings/place?city=Paris")
    assert "Paris Île-de-France, France · Europe/Paris" in page
    assert "Paris Texas, United States · America/Chicago" in page

    texas = {"latitude": "33.66094", "longitude": "-95.55551", "timezone": "America/Chicago"}
    response = _post(client, "/settings/place", texas | {"label": "Paris, Texas, United States"})

    assert response.location == "/settings"
    saved = load_settings(data / "settings.json")
    assert saved.location == Location(33.66094, -95.55551, "America/Chicago")
    assert saved.curation == custom.curation
    page = _page(client, "/settings")
    assert "Your place is now Paris, Texas, United States." in page


def test_an_item_too_few_for_outfits_ends_the_setup_on_the_usual_page(
    client: FlaskClient, data: Path
) -> None:
    _post(client, "/setup/skip")
    build_app(data).add_item(
        ItemDetails("tee", Category.TOP, 1, frozenset({DressCode.CASUAL})),
        _photo(0),
    )

    assert client.get("/setup").location == "/"
    assert "Not enough clothes yet" in _page(client, "/")


def _point_at(data: Path, bfl: FakeBfl) -> None:
    """Sends the app's BFL requests to the stand-in, keeping the other settings."""
    settings = load_settings(data / "settings.json")
    imaging = BflSettings(endpoint=bfl.base_url)
    save_settings(data / "settings.json", replace(settings, imaging=imaging))
