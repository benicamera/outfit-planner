"""Who may use the web UI: requests must name this machine, every response limits what a page
may load, and with a password the app asks for it before anything else."""

import os
import socket
import subprocess
import sys
import time
import urllib.error
import urllib.request
from pathlib import Path

import pytest
from flask.testing import FlaskClient

from outfit_planner.adapters.inbound.web.app import create_app
from outfit_planner.adapters.inbound.web.settings_form import values_of
from outfit_planner.config import Settings, load_settings, save_settings
from outfit_planner.domain.curation import CurationSettings
from outfit_planner.domain.wardrobe import DressCode

PASSWORD = "correct horse battery staple"
PASSWORD_VARIABLE = "OUTFIT_PLANNER_PASSWORD"
SAME_SITE = {"Origin": "http://localhost"}


@pytest.fixture
def data(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Path:
    monkeypatch.delenv("BFL_API_KEY", raising=False)
    monkeypatch.delenv(PASSWORD_VARIABLE, raising=False)
    return tmp_path / "data"


@pytest.fixture
def guarded(data: Path) -> FlaskClient:
    """The app with a password, as `serve` builds it for another address."""
    return create_app(data, ["0.0.0.0"], PASSWORD).test_client()


def _sign_in(client: FlaskClient, password: str = PASSWORD, after: str = "") -> str:
    """Signs in from the sign-in page and returns where the app sends the browser."""
    url = f"/login?next={after}" if after else "/login"
    response = client.post(url, data={"password": password}, headers=SAME_SITE)
    assert response.status_code == 302
    return response.location


def test_a_page_on_a_domain_that_points_here_cannot_change_the_settings(data: Path) -> None:
    """Served on all interfaces, a page of attacker.example whose name resolves to this
    machine sends the settings form with its own Host and Origin."""
    keywords = {DressCode.FORMAL: ("gala",)}
    data.mkdir(parents=True)
    save_settings(data / "settings.json", Settings(CurationSettings(dress_code_keywords=keywords)))
    client = create_app(data, ["0.0.0.0"], PASSWORD).test_client()
    attack = {"Host": "attacker.example:8000", "Origin": "http://attacker.example:8000"}

    response = client.post("/settings", data=values_of(Settings()), headers=attack)

    assert response.status_code == 400
    saved = load_settings(data / "settings.json")
    assert saved.curation.dress_code_keywords == keywords


@pytest.mark.parametrize(
    "host",
    ["localhost:8000", "LOCALHOST", "127.0.0.1:8000", "[::1]:8000", "192.168.1.10:8000"],
)
def test_requests_that_name_this_machine_by_address_or_localhost_are_answered(
    data: Path, host: str
) -> None:
    client = create_app(data).test_client()

    assert client.get("/wardrobe", headers={"Host": host}).status_code == 200


@pytest.mark.parametrize(
    "host",
    ["attacker.example", "localhost.attacker.example", "127.0.0.1.nip.io", "evil@localhost"],
)
def test_requests_that_name_another_host_are_refused(data: Path, host: str) -> None:
    client = create_app(data, ["pi.local"]).test_client()

    assert client.get("/", headers={"Host": host}).status_code == 400


def test_a_host_name_the_app_was_given_is_answered(data: Path) -> None:
    client = create_app(data, ["pi.local"]).test_client()

    assert client.get("/wardrobe", headers={"Host": "Pi.Local:8000"}).status_code == 200
    assert client.get("/wardrobe", headers={"Host": "other.local:8000"}).status_code == 400


@pytest.mark.parametrize(
    "url", ["/", "/wardrobe", "/settings", "/static/app.css", "/photos/" + "a" * 64, "/nowhere"]
)
def test_every_response_lets_only_the_app_load_its_parts_and_no_site_frame_it(
    data: Path, url: str
) -> None:
    response = create_app(data).test_client().get(url)

    headers = response.headers
    assert headers["Content-Security-Policy"] == (
        "default-src 'self'; img-src 'self' data:; object-src 'none'; "
        "base-uri 'none'; form-action 'self'; frame-ancestors 'none'"
    )
    assert headers["X-Frame-Options"] == "DENY"
    assert headers["Referrer-Policy"] == "same-origin"
    assert headers["X-Content-Type-Options"] == "nosniff"


def test_without_a_password_the_app_opens_without_signing_in(data: Path) -> None:
    client = create_app(data).test_client()

    assert client.get("/wardrobe").status_code == 200
    assert client.get("/login").location == "/"
    assert "Sign out" not in client.get("/settings").get_data(as_text=True)


def test_with_a_password_a_page_asks_for_it_and_opens_once_it_is_given(
    guarded: FlaskClient,
) -> None:
    asked = guarded.get("/wardrobe?type=top")
    page = guarded.get(asked.location)

    assert asked.status_code == 302
    assert asked.location == "/login?next=/wardrobe?type%3Dtop"
    assert page.status_code == 200
    assert "Sign in" in page.get_data(as_text=True)
    assert _sign_in(guarded, after="/wardrobe?type%3Dtop") == "/wardrobe?type=top"
    assert guarded.get("/wardrobe?type=top").status_code == 200


def test_a_wrong_password_is_refused_and_opens_nothing(guarded: FlaskClient) -> None:
    response = guarded.post("/login", data={"password": "guess"}, headers=SAME_SITE)

    assert response.status_code == 403
    assert "That is not the password." in response.get_data(as_text=True)
    assert guarded.get("/").location == "/login?next=/"


def test_a_form_sent_before_signing_in_changes_nothing(guarded: FlaskClient, data: Path) -> None:
    response = guarded.post("/settings", data=values_of(Settings()), headers=SAME_SITE)

    assert response.location == "/login"
    assert not (data / "settings.json").exists()


@pytest.mark.parametrize("url", ["/day/2026-12-17/images/status", "/photos/" + "a" * 64])
def test_pictures_and_their_states_wait_for_the_password(guarded: FlaskClient, url: str) -> None:
    assert guarded.get(url).status_code == 302


def test_the_sign_in_page_loads_its_style_without_the_password(guarded: FlaskClient) -> None:
    assert guarded.get("/static/app.css").status_code == 200


@pytest.mark.parametrize(
    "after", ["//attacker.example/", "https://attacker.example/", "/\\attacker.example"]
)
def test_signing_in_never_sends_the_browser_to_another_site(
    guarded: FlaskClient, after: str
) -> None:
    assert _sign_in(guarded, after=after) == "/"


def test_signing_out_asks_for_the_password_again(guarded: FlaskClient) -> None:
    _sign_in(guarded)
    settings = guarded.get("/settings").get_data(as_text=True)

    response = guarded.post("/logout", headers=SAME_SITE)

    assert "Sign out" in settings
    assert response.location == "/login"
    assert guarded.get("/").location == "/login?next=/"


def _free_port() -> int:
    with socket.socket() as probe:
        probe.bind(("127.0.0.1", 0))
        return probe.getsockname()[1]


def _environment() -> dict[str, str]:
    return {k: v for k, v in os.environ.items() if k not in {"BFL_API_KEY", PASSWORD_VARIABLE}}


def _serve(data: Path, *options: str) -> list[str]:
    return [sys.executable, "-m", "outfit_planner", "--data-dir", str(data), "serve", *options]


def test_serving_to_other_devices_without_a_password_is_refused(data: Path) -> None:
    port = str(_free_port())

    refused = subprocess.run(
        _serve(data, "--host", "0.0.0.0", "--port", port),
        env=_environment(),
        capture_output=True,
        text=True,
        timeout=20,
    )

    assert refused.returncode == 1
    assert PASSWORD_VARIABLE in refused.stderr
    assert str(data / "password") in refused.stderr


def _status(url: str, host: str) -> tuple[int, str]:
    """The status and page of a GET with the given Host, bypassing any proxy, once the server
    answers."""
    opener = urllib.request.build_opener(urllib.request.ProxyHandler({}))
    deadline = time.monotonic() + 10
    while True:
        try:
            with opener.open(urllib.request.Request(url, headers={"Host": host})) as response:
                return response.status, response.read().decode()
        except urllib.error.HTTPError as error:
            return error.code, ""
        except OSError:
            if time.monotonic() > deadline:
                raise
            time.sleep(0.1)


def test_served_to_other_devices_the_app_asks_for_the_password_from_its_file(
    data: Path,
) -> None:
    data.mkdir(parents=True)
    (data / "password").write_text(PASSWORD + "\n")
    port = _free_port()
    server = subprocess.Popen(
        _serve(data, "--host", "0.0.0.0", "--port", str(port), "--allow-host", "pi.local"),
        env=_environment(),
        stdout=subprocess.DEVNULL,
        stderr=subprocess.DEVNULL,
    )
    try:
        named = _status(f"http://127.0.0.1:{port}/", f"pi.local:{port}")
        other = _status(f"http://127.0.0.1:{port}/", f"attacker.example:{port}")
    finally:
        server.terminate()
        server.wait(timeout=10)

    assert named[0] == 200
    assert "Sign in" in named[1]
    assert other[0] == 400
