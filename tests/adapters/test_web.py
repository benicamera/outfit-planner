import html
import io
import json
import re
import socket
import subprocess
import sys
import threading
import time
import urllib.request
from collections import Counter
from collections.abc import Iterator
from datetime import date, timedelta
from html.parser import HTMLParser
from pathlib import Path

import cv2
import numpy as np
import pytest
from flask.testing import FlaskClient
from werkzeug.test import TestResponse

from outfit_planner.adapters.inbound.web.app import create_app
from outfit_planner.adapters.inbound.web.format import long_date, short_date
from outfit_planner.adapters.outbound.imaging.shrink import STORED_MAX_PIXELS
from outfit_planner.adapters.outbound.storage import files
from outfit_planner.adapters.outbound.storage.files import folder_lock
from outfit_planner.application.ports import Image
from outfit_planner.bootstrap import build_app
from outfit_planner.config import Settings, save_settings
from outfit_planner.domain.wardrobe import Category, ClothingItem, DressCode, ItemDetails
from tests.adapters.fake_bfl import API_KEY, FakeBfl, running
from tests.builders import oversized_png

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
SAME_SITE = {"Origin": "http://localhost"}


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
    """A data folder that has been set up: it has settings, the defaults."""
    monkeypatch.delenv("BFL_API_KEY", raising=False)
    folder = tmp_path / "data"
    folder.mkdir()
    save_settings(folder / "settings.json", Settings())
    return folder


def _add(data: Path, *names: str) -> dict[str, ClothingItem]:
    """Adds the items of the wardrobe with these names, or all of them, and returns each by
    name."""
    app = build_app(data)
    return {
        name: app.add_item(
            ItemDetails(name, category, warmth, frozenset({DressCode.CASUAL}), waterproof=dry),
            Image(_png(number), "image/png"),
        )
        for number, (name, category, warmth, dry) in enumerate(WARDROBE)
        if not names or name in names
    }


@pytest.fixture
def items(data: Path) -> dict[str, ClothingItem]:
    """Adds the wardrobe and returns each item by name."""
    return _add(data)


@pytest.fixture
def client(data: Path) -> FlaskClient:
    return create_app(data).test_client()


def _page(client: FlaskClient, url: str = "/") -> str:
    response = client.get(url)
    assert response.status_code == 200
    return response.get_data(as_text=True)


def _post(client: FlaskClient, url: str, data: dict[str, object] | None = None) -> TestResponse:
    """A form sent from the app's own page, as a browser sends it."""
    return client.post(url, data=data or {}, headers=SAME_SITE)


def _at(path: str = "") -> str:
    """The address of today's page, or of `path` under it, as its forms name it."""
    return f"/day/{date.today().isoformat()}{path}"


def _worn(data: Path) -> list[str] | None:
    """The names of the items stored as worn today."""
    app = build_app(data)
    day = app.suggestions.get(date.today())
    if day is None or day.worn is None:
        return None
    return sorted(item.details.name for item in app.wardrobe.get_many(day.worn.item_ids))


def _undo(page: str) -> str:
    """Where the Undo button of the page's notice sends its form."""
    [action] = re.findall(r'<form method="post" action="([^"]+)"><button[^>]*>Undo</button>', page)
    return html.unescape(action)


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


def test_a_wardrobe_that_makes_no_outfit_says_what_to_add(client: FlaskClient, data: Path) -> None:
    _add(data, "tee", "sneakers")

    page = text(_page(client))

    assert "Not enough clothes yet" in page
    assert (
        "Your wardrobe makes no outfit for today. Each outfit needs a top and a bottom, or a"
        " one-piece, and a pair of shoes. Add a bottom or a one-piece to get a first one."
    ) in page
    assert "Add an item" in page


def test_a_wardrobe_of_two_outfits_offers_both_and_says_what_to_add(
    client: FlaskClient, data: Path
) -> None:
    _add(data, "tee", "sweater", "jeans", "sneakers")

    html = _page(client)
    page = text(html)

    assert [len(outfit) for outfit in _outfits(data)] == [3, 3]
    assert "Outfit 2 of 2" in page
    assert (
        "Your wardrobe makes only 2 outfits for today. Add one more piece of clothing"
        " (not an accessory) to get three."
    ) in page
    assert "You have seen every outfit your wardrobe makes for today." in page
    assert re.search(r"<button class=\"text-button\" disabled>Show new outfits", html)


def test_new_outfits_offer_the_last_ones_the_wardrobe_makes(
    client: FlaskClient, data: Path
) -> None:
    _add(data, "tee", "sweater", "jeans", "shorts", "dress", "sneakers")
    _page(client)
    first = _outfits(data)

    rerolled = text(_page(client, _post(client, _at("/reroll")).location))
    last = _outfits(data)
    refused = text(_page(client, _post(client, _at("/reroll")).location))

    assert (len(first), len(last)) == (3, 2)
    assert not {tuple(outfit) for outfit in last} & {tuple(outfit) for outfit in first}
    assert "Here are the last two new outfits." in rerolled
    assert "You have seen every outfit your wardrobe makes for today." in refused
    assert _outfits(data) == last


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


def test_a_picture_whose_item_photo_is_gone_could_not_be_drawn_and_the_others_are(
    items: dict[str, ClothingItem], data: Path, bfl: FakeBfl
) -> None:
    bfl.statuses = ["Pending"]
    app = build_app(data)
    app.curate_day(date.today())
    outfits = [outfit.items for outfit in app.day_view(date.today()).outfits]
    count = Counter(item.id for outfit in outfits for item in outfit)
    lost = next(item for outfit in outfits for item in outfit if count[item.id] == 1)
    for photo in (data / "photos").glob(f"{lost.photo}.*"):
        photo.unlink()
    client = create_app(data).test_client()

    page = text(_page(client))
    states = client.get(_at("/images/status")).get_json()

    assert page.count("Your picture could not be drawn.") == 1
    assert page.count("Your picture is being drawn.") == 2
    assert sorted(states.values()) == ["failed", "rendering", "rendering"]
    assert client.get(f"/photos/{lost.photo}").status_code == 404
    assert len(bfl.submitted) == 2


def test_reloading_today_does_not_submit_a_moderated_picture_again(
    items: dict[str, ClothingItem], data: Path, bfl: FakeBfl
) -> None:
    bfl.statuses = ["Request Moderated"]
    client = create_app(data).test_client()
    _page(client)
    states = client.get(_at("/images/status")).get_json()

    pages = [text(_page(client)) for _ in range(6)]

    assert sorted(states.values()) == ["failed"] * 3
    assert all(page.count("Your picture could not be drawn.") == 3 for page in pages)
    assert len(bfl.submitted) == 3


def test_new_outfits_past_the_daily_budget_are_not_drawn(
    items: dict[str, ClothingItem], data: Path, bfl: FakeBfl
) -> None:
    bfl.statuses = ["Pending"]
    bfl.submit_extra = {"cost": 9}
    imaging = {"endpoint": bfl.base_url, "daily_budget_credits": 20}
    (data / "settings.json").write_text(json.dumps({"imaging": imaging}))
    client = create_app(data).test_client()

    first = text(_page(client))
    _post(client, _at("/reroll"))
    rerolled = text(_page(client))

    assert first.count("Your picture is being drawn.") == 3
    assert rerolled.count("Your picture could not be drawn.") == 3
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


@pytest.mark.parametrize(
    "fetch",
    [
        {"Sec-Fetch-Site": "cross-site", "Sec-Fetch-Mode": "no-cors", "Sec-Fetch-Dest": "image"},
        {"Sec-Fetch-Site": "cross-site", "Sec-Fetch-Mode": "cors", "Sec-Fetch-Dest": "empty"},
        {"Sec-Fetch-Site": "cross-site", "Sec-Fetch-Mode": "navigate", "Sec-Fetch-Dest": "iframe"},
        {"Sec-Fetch-Site": "same-site", "Sec-Fetch-Mode": "no-cors", "Sec-Fetch-Dest": "script"},
    ],
)
@pytest.mark.parametrize("path", [None, "", "/images/status"])
def test_another_site_cannot_load_today_in_the_background(
    items: dict[str, ClothingItem],
    data: Path,
    bfl: FakeBfl,
    path: str | None,
    fetch: dict[str, str],
) -> None:
    client = create_app(data).test_client()

    response = client.get("/" if path is None else _at(path), headers=fetch)

    assert response.status_code == 403
    assert build_app(data).suggestions.get(date.today()) is None
    assert bfl.submitted == []


def test_a_link_from_another_site_opens_today(
    items: dict[str, ClothingItem], client: FlaskClient
) -> None:
    link = {
        "Sec-Fetch-Site": "cross-site",
        "Sec-Fetch-Mode": "navigate",
        "Sec-Fetch-Dest": "document",
    }

    response = client.get("/", headers=link)

    assert response.status_code == 200
    assert "Outfit 1 of 3" in text(response.get_data(as_text=True))


def test_the_page_itself_asks_for_the_state_of_its_pictures(
    items: dict[str, ClothingItem], client: FlaskClient
) -> None:
    _page(client)
    own = {"Sec-Fetch-Site": "same-origin", "Sec-Fetch-Mode": "cors", "Sec-Fetch-Dest": "empty"}

    assert client.get(_at("/images/status"), headers=own).status_code == 200


def test_wearing_an_outfit_marks_it_worn_today(
    client: FlaskClient, items: dict[str, ClothingItem], data: Path
) -> None:
    _page(client)
    second = _outfits(data)[1]

    response = _post(client, _at("/wear/2"))
    page = text(_page(client, response.location))

    assert response.status_code == 302
    assert response.location == "/?outfit=2#outfit-2"
    assert _worn(data) == sorted(second)
    assert f"Outfit 2 of 3 {' '.join(second)} Worn today" in page
    assert "New outfits are available until you wear one." in page


def test_wearing_an_outfit_is_undone_from_its_notice(
    client: FlaskClient, items: dict[str, ClothingItem], data: Path
) -> None:
    _page(client)
    worn = _page(client, _post(client, _at("/wear/2")).location)

    response = _post(client, _undo(worn))
    page = text(_page(client, response.location))

    assert "You are wearing outfit 2 today. Undo" in text(worn)
    assert response.location == "/?outfit=2#outfit-2"
    assert _worn(data) is None
    assert "Nothing is marked as worn today." in page
    assert page.count("Wear this") == 3
    assert "Undo" not in page


def test_new_outfits_are_undone_from_their_notice_and_not_offered_again(
    client: FlaskClient, items: dict[str, ClothingItem], data: Path
) -> None:
    _page(client)
    before = _outfits(data)
    rerolled_page = _page(client, _post(client, _at("/reroll")).location)
    rerolled = _outfits(data)

    response = _post(client, _undo(rerolled_page))
    page = text(_page(client, response.location))
    undone = _outfits(data)
    _post(client, _at("/reroll"))

    assert "Here are three new outfits. Undo" in text(rerolled_page)
    assert response.location == "/"
    assert "The outfits from before are back." in page
    assert "Show earlier outfits" not in page
    assert undone == before
    offered = {tuple(each) for each in [*before, *rerolled]}
    assert not {tuple(each) for each in _outfits(data)} & offered


def test_an_outfit_recorded_as_worn_is_undone_from_its_notice(
    client: FlaskClient, items: dict[str, ClothingItem], data: Path
) -> None:
    chosen = [items[name].id for name in ("dress", "boots", "coat")]
    recorded = _page(client, _post(client, _at("/wore"), {"item": chosen}).location)

    _post(client, _undo(recorded))

    assert "Saved what you wore today. Undo" in text(recorded)
    assert _worn(data) is None


@pytest.mark.parametrize("path", ["/undo/choice", "/undo/reroll"])
def test_an_undo_with_nothing_to_undo_says_so(
    client: FlaskClient, items: dict[str, ClothingItem], data: Path, path: str
) -> None:
    _page(client)
    before = _outfits(data)

    response = _post(client, _at(path))

    assert "There is nothing to undo." in text(_page(client, response.location))
    assert (_outfits(data), _worn(data)) == (before, None)


def test_new_outfits_replace_the_three_shown(
    client: FlaskClient, items: dict[str, ClothingItem], data: Path
) -> None:
    _page(client)
    before = _outfits(data)

    response = _post(client, _at("/reroll"))
    page = text(_page(client, response.location))

    after = _outfits(data)
    assert response.status_code == 302
    assert len(after) == 3
    assert not {tuple(outfit) for outfit in after} & {tuple(outfit) for outfit in before}
    assert "Show earlier outfits (3)" in page


def test_new_outfits_are_refused_once_one_is_worn(
    client: FlaskClient, items: dict[str, ClothingItem], data: Path
) -> None:
    _page(client)
    _post(client, _at("/wear/1"))
    worn = _outfits(data)

    response = _post(client, _at("/reroll"))
    page = text(_page(client, response.location))

    assert "You have worn an outfit today, so today's outfits stay as they are." in page
    assert _outfits(data) == worn


def test_an_outfit_that_was_not_suggested_is_recorded(
    client: FlaskClient, items: dict[str, ClothingItem], data: Path
) -> None:
    # The curator suggests no accessories, so with the scarf this outfit is never offered.
    scarf = build_app(data).add_item(
        ItemDetails("scarf", Category.ACCESSORY, 3, frozenset({DressCode.CASUAL})),
        Image(_png(9), "image/png"),
    )
    form = text(_page(client, _at("/wore")))
    chosen = [items[name].id for name in ("dress", "boots", "coat")]

    response = _post(client, _at("/wore"), {"item": ["", *chosen, scarf.id, ""]})
    page = text(_page(client, response.location))

    assert "Shoes None boots sneakers" in form
    assert "Accessories scarf" in form
    assert (response.status_code, response.location) == (302, "/")
    assert _worn(data) == ["boots", "coat", "dress", "scarf"]
    assert "You wore something else today: dress, coat, boots, scarf." in page
    assert "Worn today" not in page


def test_an_outfit_that_cannot_be_worn_is_refused_on_the_form(
    client: FlaskClient, items: dict[str, ClothingItem], data: Path
) -> None:
    boots = items["boots"].id

    response = _post(client, _at("/wore"), {"item": [boots]})

    page = response.get_data(as_text=True)
    assert response.status_code == 400
    assert "An outfit needs one top and one bottom, or one one-piece." in text(page)
    assert f'<option value="{boots}" selected>' in page
    assert _worn(data) is None


def test_an_earlier_outfit_can_still_be_worn(
    client: FlaskClient, items: dict[str, ClothingItem], data: Path
) -> None:
    _page(client)
    first = _outfits(data)[0]
    _post(client, _at("/reroll"))
    earlier = _page(client, _at("/earlier"))
    hidden = re.findall(r'<input type="hidden" name="item" value="([0-9a-f]+)">', earlier)

    response = _post(client, _at("/wore"), {"item": hidden[: len(first)]})

    assert ", ".join(first) in text(earlier)
    assert response.status_code == 302
    assert _worn(data) == sorted(first)


@pytest.mark.parametrize("path", ["/wear/1", "/reroll", "/wore", "/undo/choice", "/undo/reroll"])
@pytest.mark.parametrize(
    "headers",
    [{}, {"Origin": "http://attacker.example"}, {"Referer": "http://attacker.example/x"}],
)
def test_a_form_sent_from_another_site_is_refused(
    client: FlaskClient,
    items: dict[str, ClothingItem],
    data: Path,
    path: str,
    headers: dict[str, str],
) -> None:
    _page(client)
    before = _outfits(data)

    response = client.post(_at(path), data={"item": [items["dress"].id]}, headers=headers)

    assert response.status_code == 403
    assert (_outfits(data), _worn(data)) == (before, None)


def test_a_form_whose_page_is_named_only_by_the_referer_is_accepted(
    client: FlaskClient, items: dict[str, ClothingItem], data: Path
) -> None:
    _page(client)

    response = client.post(_at("/wear/1"), headers={"Referer": "http://localhost/?outfit=1"})

    assert response.status_code == 302
    assert _worn(data) == sorted(_outfits(data)[0])


def test_a_choice_waits_until_no_command_holds_the_folder(
    client: FlaskClient, items: dict[str, ClothingItem], data: Path
) -> None:
    _page(client)
    answered = threading.Event()

    def choose() -> None:
        _post(client, _at("/wear/1"))
        answered.set()

    with folder_lock(data):
        worker = threading.Thread(target=choose)
        worker.start()
        waited = not answered.wait(0.3)
        stored_meanwhile = _worn(data)
    worker.join(timeout=10)

    assert waited
    assert stored_meanwhile is None
    assert answered.is_set()
    assert _worn(data) == sorted(_outfits(data)[0])


def test_a_page_says_busy_while_a_command_holds_the_folder_too_long(
    client: FlaskClient, data: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr(files, "LOCK_TIMEOUT_S", 0.2)

    with folder_lock(data):
        response = client.get("/wardrobe?type=shoes")

    assert response.status_code == 503
    assert response.headers["Retry-After"] == "5"
    assert "Busy for a moment" in text(response.get_data(as_text=True))
    assert 'href="/wardrobe?type=shoes"' in response.get_data(as_text=True)


def test_a_damaged_day_file_of_today_is_curated_again(
    client: FlaskClient, items: dict[str, ClothingItem], data: Path
) -> None:
    (data / "days").mkdir()
    (data / "days" / f"{date.today().isoformat()}.json").write_text('{"rounds": [', "utf-8")

    page = text(_page(client))

    outfits = _outfits(data)
    assert len(outfits) == 3
    for number, names in enumerate(outfits, start=1):
        assert f"Outfit {number} of 3 {' '.join(names)}" in page


def test_a_damaged_wardrobe_file_is_named_on_a_friendly_error_page(
    client: FlaskClient, data: Path
) -> None:
    (data / "wardrobe.json").write_text("not json", encoding="utf-8")

    response = client.get("/")

    assert response.status_code == 500
    page = text(response.get_data(as_text=True))
    assert "Something went wrong" in page
    assert "wardrobe.json" in page


def test_an_unexpected_error_shows_a_friendly_page(client: FlaskClient, data: Path) -> None:
    (data / "photos").write_text("not a folder", encoding="utf-8")

    response = _post(client, "/wardrobe/add", _add_form())

    assert response.status_code == 500
    page = text(response.get_data(as_text=True))
    assert "Something went wrong" in page
    assert "outfit-planner serve shows what happened" in page


def test_the_status_of_the_pictures_follows_their_renders(
    items: dict[str, ClothingItem], data: Path, bfl: FakeBfl
) -> None:
    bfl.statuses = ["Pending"] * 3 + ["Ready"]  # one answer per check, shared by the jobs
    client = create_app(data).test_client()
    _page(client)
    keys = [outfit.key for outfit in build_app(data).day_view(date.today()).outfits]

    first = client.get(_at("/images/status")).get_json()
    second = client.get(_at("/images/status")).get_json()
    served = client.get(f"/images/{keys[0]}")

    assert first == dict.fromkeys(keys, "rendering")
    assert second == dict.fromkeys(keys, "ready")
    assert (served.status_code, served.data) == (200, bfl.image)
    assert text(_page(client)).count("Your picture is being drawn.") == 0


def _headings(page: str) -> list[str]:
    return re.findall(r"<h2>([^<]*)</h2>", page)


def _add_form(**fields: object) -> dict[str, object]:
    """A filled-in form for a new item: a shirt with a photo, changed by `fields`."""
    form: dict[str, object] = {
        "name": "shirt",
        "category": "top",
        "warmth": "2",
        "dress_code": ["casual", "smart_casual"],
        "colors": "white, blue ",
        "description": "",
        "wash_wears": "",
        "wash_days": "",
        "photo": (io.BytesIO(_png(12)), "shirt.png", "image/png"),
    }
    return {key: value for key, value in (form | fields).items() if value is not None}


def test_the_wardrobe_shows_every_item_with_its_photo(
    client: FlaskClient, items: dict[str, ClothingItem]
) -> None:
    page = _page(client, "/wardrobe")

    assert "8 items." in text(page)
    assert sorted(_headings(page)) == sorted(items)
    for item in items.values():
        assert f'src="/photos/{item.photo}"' in page
    assert "Top. Warmth 1 of 5. Casual." in text(page)
    assert "Outerwear. Warmth 4 of 5. Casual. Waterproof." in text(page)


@pytest.mark.parametrize(
    ("kind", "names"),
    [
        ("shoes", ["boots", "sneakers"]),
        ("top", ["sweater", "tee"]),
        ("one-piece", ["dress"]),
        ("wash", []),
        ("retired", []),
        ("nonsense", [name for name, *_ in WARDROBE]),
    ],
)
def test_a_filter_shows_only_its_items(
    client: FlaskClient, items: dict[str, ClothingItem], kind: str, names: list[str]
) -> None:
    page = _page(client, f"/wardrobe?type={kind}")

    assert sorted(_headings(page)) == sorted(names)
    assert "8 items." in text(page)


def test_an_item_is_added_with_its_photo(client: FlaskClient, data: Path) -> None:
    response = client.post(
        "/wardrobe/add",
        data=_add_form(waterproof="on", wash_wears="2", wash_days="1"),
        headers=SAME_SITE,
    )
    page = _page(client, response.location)

    [shirt] = build_app(data).wardrobe.active_items()
    assert (response.status_code, response.location) == (302, "/wardrobe")
    assert "Added shirt." in text(page)
    assert _headings(page) == ["shirt"]
    assert shirt.details.colors == ("white", "blue")
    assert shirt.details.waterproof
    assert client.get(f"/photos/{shirt.photo}").data == _png(12)


def test_a_large_photo_is_stored_shrunk(client: FlaskClient, data: Path) -> None:
    ok, large = cv2.imencode(".png", np.full((3000, 2000, 3), 90, dtype=np.uint8))
    assert ok
    photo = (io.BytesIO(large.tobytes()), "shirt.png", "image/png")

    client.post("/wardrobe/add", data=_add_form(photo=photo), headers=SAME_SITE)

    [shirt] = build_app(data).wardrobe.active_items()
    served = client.get(f"/photos/{shirt.photo}")
    pixels = cv2.imdecode(np.frombuffer(served.data, np.uint8), cv2.IMREAD_COLOR)
    assert served.mimetype == "image/jpeg"
    assert pixels is not None
    assert pixels.shape[0] * pixels.shape[1] <= STORED_MAX_PIXELS


@pytest.mark.parametrize(
    ("fields", "refusal"),
    [
        ({"photo": None}, "Choose a photo of the item."),
        (
            {"photo": (io.BytesIO(b"hi\n"), "shirt.png", "image/png")},
            "The photo is not a BMP, JPEG, PNG, TIFF or WEBP image.",
        ),
        (
            {"photo": (io.BytesIO(oversized_png()), "shirt.png", "image/png")},
            "The photo has more than 64 megapixels; save a smaller copy.",
        ),
        ({"dress_code": None}, "An item must suit at least one dress code."),
        ({"category": "hat"}, "Choose the kind of item."),
        ({"warmth": "9"}, "Warmth must be 1 to 5, got 9."),
        ({"wash_wears": "2"}, "Give both the wears before a wash and the days it takes."),
        ({"name": "  "}, "An item needs a name."),
    ],
)
def test_an_item_that_cannot_be_added_is_refused_on_the_form(
    client: FlaskClient, data: Path, fields: dict[str, object], refusal: str
) -> None:
    response = client.post("/wardrobe/add", data=_add_form(**fields), headers=SAME_SITE)

    page = response.get_data(as_text=True)
    assert response.status_code == 400
    assert refusal in text(page)
    assert 'value="white, blue "' in page
    assert build_app(data).wardrobe.active_items() == []


def test_a_retired_item_leaves_the_wardrobe(
    client: FlaskClient, items: dict[str, ClothingItem]
) -> None:
    response = _post(client, f"/wardrobe/{items['boots'].id}/retire", {"type": "shoes"})
    page = _page(client, response.location)

    assert response.location == "/wardrobe?type=shoes"
    assert "Retired boots. Past days still show it." in text(page)
    assert _headings(page) == ["sneakers"]


def test_retiring_an_item_is_undone_from_its_notice(
    client: FlaskClient, items: dict[str, ClothingItem], data: Path
) -> None:
    boots = items["boots"]
    retired = _page(
        client, _post(client, f"/wardrobe/{boots.id}/retire", {"type": "shoes"}).location
    )

    response = _post(client, _undo(retired))
    page = _page(client, response.location)

    assert "Retired boots. Past days still show it. Undo" in text(retired)
    assert response.location == "/wardrobe?type=shoes"
    assert "Restored boots. It can be suggested again." in text(page)
    assert _headings(page) == ["boots", "sneakers"]
    assert _stored(data, boots) == boots


def _stored(data: Path, item: ClothingItem) -> ClothingItem:
    [stored] = build_app(data).wardrobe.get_many([item.id])
    return stored


def test_the_edit_page_is_filled_in_with_the_item(
    client: FlaskClient, items: dict[str, ClothingItem]
) -> None:
    coat = items["coat"]

    page = _page(client, f"/wardrobe/{coat.id}/edit?type=outerwear")

    assert "Edit coat" in text(page)
    assert f'src="/photos/{coat.photo}"' in page
    assert 'name="name" type="text" value="coat"' in page
    assert '<option value="outerwear" selected>' in page
    assert '<option value="4" selected>' in page
    assert re.findall(r'value="(\w+)" checked', page) == ["casual"]
    assert 'name="waterproof" checked' in page
    assert 'name="type" value="outerwear"' in page


def test_an_edited_item_keeps_its_photo_unless_a_new_one_is_chosen(
    client: FlaskClient, items: dict[str, ClothingItem], data: Path
) -> None:
    tee = items["tee"]
    form = _add_form(name="White tee", category="top", warmth="2", photo=None, type="top")

    saved = _post(client, f"/wardrobe/{tee.id}/edit", form)
    page = _page(client, saved.location)
    edited = _stored(data, tee)
    _post(client, f"/wardrobe/{tee.id}/edit", form | {"photo": (io.BytesIO(_png(14)), "t.png")})
    rephotographed = _stored(data, tee)

    assert (saved.status_code, saved.location) == (302, "/wardrobe?type=top")
    assert "Saved White tee." in text(page)
    assert sorted(_headings(page)) == ["White tee", "sweater"]
    assert (edited.details.name, edited.details.warmth, edited.photo) == ("White tee", 2, tee.photo)
    assert edited.details.colors == ("white", "blue")
    assert edited.details.dress_codes == {DressCode.CASUAL, DressCode.SMART_CASUAL}
    assert client.get(f"/photos/{rephotographed.photo}").data == _png(14)
    assert rephotographed.details == edited.details


def test_saving_the_edit_page_unchanged_changes_nothing(
    client: FlaskClient, items: dict[str, ClothingItem], data: Path
) -> None:
    coat = items["coat"]
    form: dict[str, object] = {
        "name": "coat",
        "category": "outerwear",
        "warmth": "4",
        "dress_code": "casual",
        "waterproof": "on",
    }

    saved = _post(client, f"/wardrobe/{coat.id}/edit", form)

    assert saved.status_code == 302
    assert _stored(data, coat) == coat


@pytest.mark.parametrize(
    ("fields", "refusal"),
    [
        (
            {"photo": (io.BytesIO(b"avif"), "shirt.avif", "image/avif")},
            "The photo is not a BMP, JPEG, PNG, TIFF or WEBP image.",
        ),
        ({"dress_code": None}, "An item must suit at least one dress code."),
        ({"warmth": "9"}, "Warmth must be 1 to 5, got 9."),
        ({"name": "  "}, "An item needs a name."),
    ],
)
def test_an_edit_that_cannot_be_saved_is_refused_on_the_form(
    client: FlaskClient,
    items: dict[str, ClothingItem],
    data: Path,
    fields: dict[str, object],
    refusal: str,
) -> None:
    tee = items["tee"]

    response = _post(client, f"/wardrobe/{tee.id}/edit", _add_form(photo=None) | fields)

    page = response.get_data(as_text=True)
    assert response.status_code == 400
    assert refusal in text(page)
    assert 'value="white, blue "' in page
    assert _stored(data, tee) == tee


def test_the_edit_page_of_an_unknown_item_is_not_found(
    client: FlaskClient, items: dict[str, ClothingItem], data: Path
) -> None:
    assert client.get(f"/wardrobe/{'0' * 32}/edit").status_code == 404
    assert client.get("/wardrobe/..%2Fwardrobe/edit").status_code == 404
    assert _post(client, f"/wardrobe/{'0' * 32}/edit", _add_form()).status_code == 404


def test_a_retired_item_is_listed_apart_and_can_be_restored(
    client: FlaskClient, items: dict[str, ClothingItem], data: Path
) -> None:
    boots = items["boots"]
    _post(client, f"/wardrobe/{boots.id}/retire")

    retired = _page(client, "/wardrobe?type=retired")
    restored = _post(client, f"/wardrobe/{boots.id}/restore", {"type": "retired"})
    after = _page(client, restored.location)

    assert _headings(retired) == ["boots"]
    assert "7 items." in text(retired)
    assert "Restore" in text(retired)
    assert restored.location == "/wardrobe?type=retired"
    assert "Restored boots. It can be suggested again." in text(after)
    assert "Nothing is retired." in text(after)
    assert _stored(data, boots) == boots
    assert "8 items." in text(after)


def test_a_washed_item_is_in_the_wash_for_its_days(client: FlaskClient, data: Path) -> None:
    client.post("/wardrobe/add", data=_add_form(wash_wears="3", wash_days="3"), headers=SAME_SITE)
    [shirt] = build_app(data).wardrobe.active_items()

    response = _post(client, f"/wardrobe/{shirt.id}/wash")
    page = text(_page(client, response.location))
    washing = _page(client, "/wardrobe?type=wash")

    assert "Marked shirt as washed." in page
    assert f"In the wash until {short_date(date.today() + timedelta(days=2))}" in page
    assert "1 item. 1 is in the wash." in page
    assert _headings(washing) == ["shirt"]


def test_an_item_without_a_wash_cycle_is_not_washed(
    client: FlaskClient, items: dict[str, ClothingItem]
) -> None:
    response = _post(client, f"/wardrobe/{items['coat'].id}/wash")
    page = _page(client, response.location)

    assert "Coat has no wash cycle." in text(page)
    assert "In the wash until" not in text(page)


@pytest.mark.parametrize("action", ["retire", "restore", "wash"])
def test_an_item_id_that_is_malformed_or_unknown_changes_nothing(
    client: FlaskClient, items: dict[str, ClothingItem], data: Path, action: str
) -> None:
    malformed = _post(client, f"/wardrobe/..%2Fwardrobe/{action}")
    unknown = _post(client, f"/wardrobe/{'0' * 32}/{action}")

    assert malformed.status_code == 404
    assert "An item you picked is not in your wardrobe." in text(_page(client, unknown.location))
    assert len(build_app(data).wardrobe.active_items()) == len(items)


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

    assert "Add your clothes" in text(page)
    assert (items.returncode, items.stdout) == (0, "no items\n")
