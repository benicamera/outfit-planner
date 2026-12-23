import stat
from collections.abc import Iterator
from pathlib import Path

import pytest
from flask.testing import FlaskClient
from werkzeug.test import TestResponse

from outfit_planner.adapters.inbound.web.app import create_app
from outfit_planner.adapters.inbound.web.settings_form import raw_of, values_of
from outfit_planner.adapters.outbound.imaging.bfl_flux import BflSettings
from outfit_planner.config import Location, Settings, load_settings, parse_settings
from outfit_planner.domain.curation import CurationSettings
from outfit_planner.domain.wardrobe import DressCode
from tests.adapters.fake_bfl import API_KEY, FakeBfl, reply, running

SAME_SITE = {"Origin": "http://localhost"}
FEED = "https://calendar.example/private-3f9a1c/basic.ics"
KEY = "bfl-secret-key-123"


@pytest.fixture
def data(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Path:
    monkeypatch.delenv("BFL_API_KEY", raising=False)
    monkeypatch.setenv("no_proxy", "*")
    monkeypatch.delenv("OUTFIT_PLANNER_CALENDAR_URL", raising=False)
    return tmp_path / "data"


@pytest.fixture
def client(data: Path) -> FlaskClient:
    return create_app(data).test_client()


@pytest.fixture
def bfl() -> Iterator[FakeBfl]:
    with running() as fake:
        yield fake


def _page(client: FlaskClient) -> str:
    response = client.get("/settings")
    assert response.status_code == 200
    return response.get_data(as_text=True)


def _save(client: FlaskClient, **fields: str) -> TestResponse:
    """The form as the page sends it: its values, with those given in place of them."""
    form = values_of(Settings())
    form.update({name.replace("__", "."): value for name, value in fields.items()})
    return client.post("/settings", data=form, headers=SAME_SITE)


def test_the_form_reads_back_the_settings_it_shows() -> None:
    custom = Settings(
        curation=CurationSettings(
            rain_penalty=5.0,
            dress_code_keywords={DressCode.FORMAL: ("gala",)},
        ),
        location=Location(52.52, 13.41, "Europe/Berlin"),
        imaging=BflSettings(render_timeout_min=45, daily_budget_credits=12.5),
    )

    for settings in (Settings(), custom):
        assert parse_settings(raw_of(values_of(settings))) == settings


def test_saving_stores_the_settings_and_the_page_shows_them(
    client: FlaskClient, data: Path
) -> None:
    response = _save(
        client,
        location__latitude="52.52",
        location__longitude="13.41",
        location__timezone="Europe/Berlin",
        curation__rain_probability="30",
        imaging__prompt_upsampling="on",
    )

    assert response.status_code == 302
    saved = load_settings(data / "settings.json")
    assert saved.location == Location(52.52, 13.41, "Europe/Berlin")
    assert saved.curation.rain_probability == 30
    assert saved.imaging.prompt_upsampling
    page = _page(client)
    assert 'value="Europe/Berlin"' in page
    assert 'value="30"' in page


def test_trying_outfits_on_the_users_photo_is_on_until_it_is_turned_off(
    client: FlaskClient, data: Path
) -> None:
    ticked = 'name="imaging.try_on" checked'
    assert ticked in _page(client)

    _save(client, imaging__try_on="")

    assert not load_settings(data / "settings.json").imaging.try_on
    page = _page(client)
    assert 'name="imaging.try_on"' in page
    assert ticked not in page


def test_the_model_setting_can_switch_between_flux_versions(
    client: FlaskClient, data: Path
) -> None:
    for model in ("flux-3.1-image", "flux-2-pro"):
        response = _save(client, imaging__model=model)

        assert response.status_code == 302
        assert load_settings(data / "settings.json").imaging.model == model
        assert f'value="{model}"' in _page(client)


def test_a_refused_form_saves_nothing_and_keeps_what_was_typed(
    client: FlaskClient, data: Path
) -> None:
    response = _save(client, curation__rain_probability="150", location__timezone="Mars/Base")

    assert response.status_code == 400
    page = response.get_data(as_text=True)
    assert 'value="150"' in page
    assert not (data / "settings.json").exists()


def test_a_render_timeout_out_of_range_is_refused_by_its_label(
    client: FlaskClient, data: Path
) -> None:
    response = _save(client, imaging__render_timeout_min="0")

    assert response.status_code == 400
    assert "Render timeout (min) must be 1 to 1440." in response.get_data(as_text=True)
    assert not (data / "settings.json").exists()


def test_the_daily_budget_is_saved_and_a_negative_one_refused_by_its_label(
    client: FlaskClient, data: Path
) -> None:
    refused = _save(client, imaging__daily_budget_credits="-5")
    saved = _save(client, imaging__daily_budget_credits="250")

    assert refused.status_code == 400
    assert "Daily budget (credits) must be 0 or more." in refused.get_data(as_text=True)
    assert saved.status_code == 302
    assert load_settings(data / "settings.json").imaging.daily_budget_credits == 250


def test_a_secret_is_saved_for_the_user_only_and_never_shown(
    client: FlaskClient, data: Path, bfl: FakeBfl
) -> None:
    response = _save(client, bfl_api_key=KEY, calendar_url=FEED, imaging__endpoint=bfl.base_url)

    assert response.status_code == 302
    assert (data / "bfl_api_key").read_text().strip() == KEY
    assert (data / "calendar_url").read_text().strip() == FEED
    assert stat.S_IMODE((data / "bfl_api_key").stat().st_mode) == 0o600
    page = _page(client)
    assert KEY not in page
    assert "private-3f9a1c" not in page
    assert page.count("saved in the data folder") == 2


def test_an_empty_secret_keeps_the_saved_one_and_remove_deletes_it(
    client: FlaskClient, data: Path, bfl: FakeBfl
) -> None:
    _save(client, bfl_api_key=KEY, imaging__endpoint=bfl.base_url)

    _save(client, bfl_api_key="")
    assert (data / "bfl_api_key").read_text().strip() == KEY

    _save(client, **{"bfl_api_key__remove": "on"})
    assert not (data / "bfl_api_key").exists()


def test_a_typed_key_is_checked_with_bfl_without_spending_credits(
    client: FlaskClient, bfl: FakeBfl
) -> None:
    response = _save(client, bfl_api_key=API_KEY, imaging__endpoint=bfl.base_url)

    page = client.get(response.location).get_data(as_text=True)
    assert "Saved your settings." in page
    assert "BFL accepted the API key. The account has 1,234.50 credits." in page
    assert bfl.submitted == []


def test_a_refused_key_is_still_saved_and_the_page_says_bfl_refused_it(
    client: FlaskClient, data: Path, bfl: FakeBfl
) -> None:
    response = _save(client, bfl_api_key=KEY, imaging__endpoint=bfl.base_url)

    page = client.get(response.location).get_data(as_text=True)
    assert "Saved your settings." in page
    assert "BFL refused the API key" in page
    assert (data / "bfl_api_key").read_text().strip() == KEY
    assert KEY not in page


def test_a_key_bfl_cannot_check_is_still_saved_and_the_page_says_so(
    client: FlaskClient, data: Path, bfl: FakeBfl
) -> None:
    bfl.credits_reply = reply(503, {"detail": "Service Unavailable"})

    response = _save(client, bfl_api_key=API_KEY, imaging__endpoint=bfl.base_url)

    page = client.get(response.location).get_data(as_text=True)
    assert "The API key could not be checked: BFL answered 503" in page
    assert (data / "bfl_api_key").read_text().strip() == API_KEY


def test_a_save_without_a_new_key_does_not_ask_bfl(
    client: FlaskClient, data: Path, bfl: FakeBfl
) -> None:
    (data / "bfl_api_key").write_text(API_KEY)

    response = _save(client, curation__rain_probability="30", imaging__endpoint=bfl.base_url)

    page = client.get(response.location).get_data(as_text=True)
    assert "Saved your settings." in page
    assert bfl.credit_requests == 0


def test_a_calendar_url_that_would_stop_the_app_is_refused_without_naming_it(
    client: FlaskClient, data: Path
) -> None:
    bad = "ftp://calendar.example/private-3f9a1c"

    response = _save(client, calendar_url=bad, curation__rain_probability="30")

    assert response.status_code == 400
    assert "private-3f9a1c" not in response.get_data(as_text=True)
    assert not (data / "calendar_url").exists()
    assert not (data / "settings.json").exists()
    assert client.get("/wardrobe").status_code == 200


def test_the_environment_wins_over_a_saved_secret_and_the_page_says_so(
    client: FlaskClient, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setenv("BFL_API_KEY", KEY)

    page = _page(client)

    assert "set by the environment" in page
    assert KEY not in page


def test_a_form_from_another_site_is_refused(client: FlaskClient, data: Path) -> None:
    form = values_of(Settings()) | {"bfl_api_key": KEY}

    response = client.post("/settings", data=form, headers={"Origin": "http://evil.example"})

    assert response.status_code == 403
    assert not (data / "bfl_api_key").exists()


def test_saved_keywords_put_the_strictest_dress_code_first(client: FlaskClient, data: Path) -> None:
    _save(client, keywords__sport="run", keywords__formal="gala")

    codes = list(load_settings(data / "settings.json").curation.dress_code_keywords)

    assert codes.index(DressCode.FORMAL) < codes.index(DressCode.SPORT)
