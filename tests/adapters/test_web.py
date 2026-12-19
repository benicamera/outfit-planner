import json
import re
import socket
import subprocess
import sys
import time
import urllib.request
from collections.abc import Iterator
from datetime import date
from html.parser import HTMLParser
from pathlib import Path

import cv2
import numpy as np
import pytest
from flask.testing import FlaskClient

from outfit_planner.adapters.inbound.web.app import create_app
from outfit_planner.adapters.inbound.web.format import long_date
from outfit_planner.application.ports import Image
from outfit_planner.bootstrap import build_app
from outfit_planner.domain.wardrobe import Category, ClothingItem, DressCode, ItemDetails
from tests.adapters.fake_bfl import API_KEY, FakeBfl, running

WARDROBE = [
    ("tee", Category.TOP, 1, False),
    ("sweater", Category.TOP, 4, False),
    ("shorts", Category.BOTTOM, 1, False),
    ("jeans", Category.BOTTOM, 3, False),
    ("dress", Category.ONE_PIECE, 2, False),
    ("sneakers", Category.SHOES, 2, False),
    ("boots", Category.SHOES, 4, True),
    ("coat", Category.OUTERWEAR, 4, True),
]
"""Two tops, two bottoms, a dress, two shoes, a coat, as in `tests.builders.wardrobe`."""
JPEG = b"\xff\xd8\xff\xe0an outfit image"


def _png(shade: int) -> bytes:
    ok, data = cv2.imencode(".png", np.full((8, 8, 3), shade * 16, dtype=np.uint8))
    assert ok
    return data.tobytes()


class _Text(HTMLParser):
    def __init__(self) -> None:
        super().__init__()
        self.parts: list[str] = []

    def handle_data(self, data: str) -> None:
        self.parts.append(data)


def text(html: str) -> str:
    """The page's text as a reader sees it, with whitespace collapsed."""
    parser = _Text()
    parser.feed(html)
    return " ".join(" ".join(parser.parts).split())


@pytest.fixture
def data(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Path:
    monkeypatch.delenv("BFL_API_KEY", raising=False)
    return tmp_path / "data"


@pytest.fixture
def items(data: Path) -> dict[str, ClothingItem]:
    """Adds the wardrobe and returns each item by name."""
    app = build_app(data)
    return {
        name: app.add_item(
            ItemDetails(name, category, warmth, frozenset({DressCode.CASUAL}), waterproof=dry),
            Image(_png(number), "image/png"),
        )
        for number, (name, category, warmth, dry) in enumerate(WARDROBE)
    }


@pytest.fixture
def client(data: Path) -> FlaskClient:
    return create_app(data).test_client()


def _page(client: FlaskClient, url: str = "/") -> str:
    response = client.get(url)
    assert response.status_code == 200
    return response.get_data(as_text=True)


def _outfits(data: Path) -> list[list[str]]:
    """The names of the items in each of today's outfits, as the page lists them."""
    view = build_app(data).day_view(date.today())
    return [[item.details.name for item in outfit.items] for outfit in view.outfits]


def test_today_shows_the_date_the_weather_and_three_outfits(
    client: FlaskClient, items: dict[str, ClothingItem], data: Path
) -> None:
    page = text(_page(client))

    assert long_date(date.today()) in page
    assert "Weather is unavailable, so these outfits ignore the forecast." in page
    outfits = _outfits(data)
    assert len(outfits) == 3
    for number, names in enumerate(outfits, start=1):
        assert f"Outfit {number} of 3 {' '.join(names)}" in page


def test_today_again_shows_the_same_outfits(
    client: FlaskClient, items: dict[str, ClothingItem], data: Path
) -> None:
    first = _page(client)

    again = _page(client)

    assert again == first


def test_the_outfit_asked_for_is_the_one_shown_on_a_wide_screen(
    client: FlaskClient, items: dict[str, ClothingItem]
) -> None:
    default = _page(client)
    second = _page(client, "/?outfit=2")
    nonsense = _page(client, "/?outfit=9")

    current = re.compile(r'<a class="thumb" href="/\?outfit=(\d)"[^>]*aria-current="true"')
    assert current.findall(default) == ["1"]
    assert current.findall(second) == ["2"]
    assert current.findall(nonsense) == ["1"]


def test_a_wardrobe_too_small_for_three_outfits_says_what_to_add(client: FlaskClient) -> None:
    page = text(_page(client))

    assert "Not enough clothes yet" in page
    assert "Add an item from a terminal with outfit-planner add" in page


def test_without_an_api_key_the_pictures_say_they_need_one(
    client: FlaskClient, items: dict[str, ClothingItem]
) -> None:
    page = _page(client)

    assert text(page).count("Pictures need a BFL API key.") == 3
    photos = set(re.findall(r'<img src="/photos/([0-9a-f]{64})"', page))
    assert photos <= {item.photo for item in items.values()}
    assert len(photos) >= 4


@pytest.fixture
def bfl(data: Path, monkeypatch: pytest.MonkeyPatch) -> Iterator[FakeBfl]:
    """A fake BFL API that the app's settings point at, with its key in the environment."""
    monkeypatch.setenv("no_proxy", "*")
    monkeypatch.setenv("BFL_API_KEY", API_KEY)
    with running() as fake:
        data.mkdir(parents=True, exist_ok=True)
        (data / "settings.json").write_text(json.dumps({"imaging": {"endpoint": fake.base_url}}))
        yield fake


def test_opening_today_starts_the_pictures_once(
    items: dict[str, ClothingItem], data: Path, bfl: FakeBfl
) -> None:
    bfl.statuses = ["Pending"]
    client = create_app(data).test_client()

    first = text(_page(client))
    again = text(_page(client))

    assert first.count("Your picture is being drawn. It takes a few minutes.") == 3
    assert again == first
    assert len(bfl.submitted) == 3


def test_a_stored_picture_is_shown_and_served(
    client: FlaskClient, items: dict[str, ClothingItem], data: Path
) -> None:
    _page(client)
    key = build_app(data).day_view(date.today()).outfits[0].key
    (data / "images" / f"{key}.jpg").parent.mkdir(exist_ok=True)
    (data / "images" / f"{key}.jpg").write_bytes(JPEG)

    page = _page(client)
    served = client.get(f"/images/{key}")

    assert f'<img class="picture" src="/images/{key}"' in page
    assert text(page).count("Pictures need a BFL API key.") == 2
    assert (served.status_code, served.data, served.mimetype) == (200, JPEG, "image/jpeg")
    assert "immutable" in served.headers["Cache-Control"]


def test_an_item_photo_is_served_by_its_hash(
    client: FlaskClient, items: dict[str, ClothingItem]
) -> None:
    served = client.get(f"/photos/{items['coat'].photo}")

    assert (served.status_code, served.data, served.mimetype) == (200, _png(7), "image/png")
    assert "immutable" in served.headers["Cache-Control"]


@pytest.mark.parametrize(
    "url",
    [
        "/images/" + "0" * 64,
        "/images/*",
        "/images/" + "[0-9a-f]" * 64,
        "/images/..%2Fsettings.json",
        "/photos/" + "0" * 64,
        "/photos/*",
        "/photos/" + "A" * 64,
        "/photos/..%2Fwardrobe.json",
    ],
)
def test_an_unknown_or_malformed_key_is_not_found(
    client: FlaskClient, items: dict[str, ClothingItem], data: Path, url: str
) -> None:
    (data / "images").mkdir()
    (data / "images" / f"{'a' * 64}.jpg").write_bytes(JPEG)
    (data / "settings.json").write_text("{}")

    assert client.get(url).status_code == 404


def test_a_request_for_another_host_name_is_refused(
    client: FlaskClient, items: dict[str, ClothingItem]
) -> None:
    response = client.get("/", headers={"Host": "attacker.example:8000"})

    assert response.status_code == 400


def _free_port() -> int:
    with socket.socket() as probe:
        probe.bind(("127.0.0.1", 0))
        return probe.getsockname()[1]


def _get(url: str, timeout_s: float = 10) -> str:
    """Waits for the server to answer, bypassing any proxy configured for the tests."""
    opener = urllib.request.build_opener(urllib.request.ProxyHandler({}))
    deadline = time.monotonic() + timeout_s
    while True:
        try:
            with opener.open(url, timeout=2) as response:
                return response.read().decode()
        except OSError:
            if time.monotonic() > deadline:
                raise
            time.sleep(0.1)


def test_serve_answers_on_this_machine_and_leaves_the_folder_unlocked(data: Path) -> None:
    port = _free_port()
    command = [sys.executable, "-m", "outfit_planner", "--data-dir", str(data)]
    server = subprocess.Popen(
        [*command, "serve", "--port", str(port)],
        stdout=subprocess.DEVNULL,
        stderr=subprocess.DEVNULL,
    )
    try:
        page = _get(f"http://127.0.0.1:{port}/")
        items = subprocess.run([*command, "items"], capture_output=True, text=True, timeout=20)
    finally:
        server.terminate()
        server.wait(timeout=10)

    assert "Not enough clothes yet" in text(page)
    assert (items.returncode, items.stdout) == (0, "no items\n")
