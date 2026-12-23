"""Days other than today in the web UI: a past day, tomorrow, and the History page."""

import dataclasses
import json
import re
from collections.abc import Iterator
from datetime import date, timedelta
from pathlib import Path

import cv2
import numpy as np
import pytest
from flask.testing import FlaskClient

from outfit_planner.adapters.inbound.web.app import create_app
from outfit_planner.adapters.inbound.web.format import day_title
from outfit_planner.application.ports import Image
from outfit_planner.bootstrap import build_app
from outfit_planner.config import Settings, save_settings
from outfit_planner.domain.wardrobe import Category, DressCode, ItemDetails
from tests.adapters.fake_bfl import API_KEY, FakeBfl, running
from tests.adapters.test_web import SAME_SITE, WARDROBE, text
from tests.fakes import FixedClock

TODAY = date.today()
YESTERDAY = TODAY - timedelta(days=1)
TOMORROW = TODAY + timedelta(days=1)
SCARF = ("scarf", Category.ACCESSORY, 3, False)
EVERY_NAME = [name for name, *_ in WARDROBE]
JPEG = b"\xff\xd8\xff\xe0an outfit image"


@pytest.fixture
def data(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Path:
    """A data folder with the wardrobe of `tests.adapters.test_web` in it."""
    monkeypatch.delenv("BFL_API_KEY", raising=False)
    return stocked(tmp_path / "data")


def stocked(folder: Path, *names: str) -> Path:
    """A set-up data folder, with the default settings and the items of
    `tests.adapters.test_web`'s wardrobe (or the scarf) with these names, or all but the scarf."""
    app = build_app(folder)
    save_settings(folder / "settings.json", Settings())
    for shade, (name, category, warmth, dry) in enumerate([*WARDROBE, SCARF]):
        if name not in (names or EVERY_NAME):
            continue
        ok, photo = cv2.imencode(".png", np.full((8, 8, 3), shade * 16, dtype=np.uint8))
        assert ok
        details = ItemDetails(name, category, warmth, frozenset({DressCode.CASUAL}), waterproof=dry)
        app.add_item(details, Image(photo.tobytes(), "image/png"))
    return folder


@pytest.fixture
def client(data: Path) -> FlaskClient:
    return create_app(data).test_client()


def lived(data: Path, day: date, wore: int | None = None) -> list[list[str]]:
    """Curates `day` as it was curated when it was today and, given `wore`, wears that outfit
    of it. Returns the names in each of its outfits."""
    app = build_app(data)
    dataclasses.replace(app.curate_day, clock=FixedClock(day))(day)
    if wore is not None:
        app.choose_outfit(day, wore - 1)
    return [[item.details.name for item in outfit.items] for outfit in app.day_view(day).outfits]


def worn(data: Path, day: date) -> list[str] | None:
    suggestion = build_app(data).suggestions.get(day)
    if suggestion is None or suggestion.worn is None:
        return None
    items = build_app(data).wardrobe.get_many(suggestion.worn.item_ids)
    return sorted(item.details.name for item in items)


def page(client: FlaskClient, url: str) -> str:
    response = client.get(url)
    assert response.status_code == 200
    return response.get_data(as_text=True)


def test_a_past_day_shows_what_it_offered_and_what_was_worn(
    client: FlaskClient, data: Path
) -> None:
    offered = lived(data, YESTERDAY, wore=1)

    shown = text(page(client, f"/day/{YESTERDAY}"))

    assert day_title(YESTERDAY, TODAY) in shown
    assert "This day is over. You can still change what you wore." in shown
    assert f"Outfit 1 of 3 {' '.join(offered[0])} Worn yesterday" in shown
    assert shown.count("I wore this") == 2
    assert shown.count("No picture was drawn of this outfit.") == 3
    assert "new outfits" not in shown.lower()


def test_the_choice_of_a_past_day_is_corrected_and_undone_from_its_notice(
    client: FlaskClient, data: Path
) -> None:
    offered = lived(data, YESTERDAY, wore=1)

    response = client.post(f"/day/{YESTERDAY}/wear/3", headers=SAME_SITE)
    corrected = page(client, response.location)
    corrected_worn = worn(data, YESTERDAY)
    [undo] = re.findall(
        r'<form method="post" action="([^"]+)"><button[^>]*>Undo</button>', corrected
    )
    undone = text(page(client, client.post(undo, headers=SAME_SITE).location))

    assert response.location == f"/day/{YESTERDAY}?outfit=3#outfit-3"
    assert "You wore outfit 3 yesterday. Undo" in text(corrected)
    assert corrected_worn == sorted(offered[2])
    assert "Nothing is marked as worn yesterday." in undone
    assert worn(data, YESTERDAY) is None


def test_what_was_worn_on_a_past_day_is_recorded_on_its_form(
    client: FlaskClient, data: Path
) -> None:
    lived(data, YESTERDAY, wore=1)
    # added after the day was curated, so no outfit it offered can be the one worn
    stocked(data, "scarf")
    chosen = [
        item.id
        for item in build_app(data).wardrobe.active_items()
        if item.details.name in {"dress", "boots", "scarf"}
    ]

    form = text(page(client, f"/day/{YESTERDAY}/wore"))
    response = client.post(f"/day/{YESTERDAY}/wore", data={"item": chosen}, headers=SAME_SITE)

    assert "What did you wear yesterday?" in form
    assert response.location == f"/day/{YESTERDAY}"
    assert worn(data, YESTERDAY) == ["boots", "dress", "scarf"]
    assert "You wore something else yesterday: dress, boots, scarf." in text(
        page(client, response.location)
    )


def test_a_past_day_gets_no_new_outfits(client: FlaskClient, data: Path) -> None:
    offered = lived(data, YESTERDAY)

    response = client.post(f"/day/{YESTERDAY}/reroll", headers=SAME_SITE)

    assert response.location == f"/day/{YESTERDAY}"
    assert "That day is over, so it gets no new outfits." in text(page(client, response.location))
    assert lived(data, YESTERDAY) == offered


@pytest.fixture
def bfl(data: Path, monkeypatch: pytest.MonkeyPatch) -> Iterator[FakeBfl]:
    monkeypatch.setenv("no_proxy", "*")
    monkeypatch.setenv("BFL_API_KEY", API_KEY)
    with running() as fake:
        (data / "settings.json").write_text(json.dumps({"imaging": {"endpoint": fake.base_url}}))
        yield fake


def test_opening_a_past_day_draws_nothing(data: Path, bfl: FakeBfl) -> None:
    lived(data, YESTERDAY)
    client = create_app(data).test_client()

    shown = text(page(client, f"/day/{YESTERDAY}"))

    assert shown.count("No picture was drawn of this outfit.") == 3
    assert bfl.submitted == []


def test_a_past_day_without_outfits_says_so_and_stays_without(
    client: FlaskClient, data: Path
) -> None:
    long_ago = date(2020, 6, 1)

    shown = text(page(client, f"/day/{long_ago}"))

    assert day_title(long_ago, TODAY) in shown
    assert "This day has no outfits." in shown
    assert build_app(data).suggestions.get(long_ago) is None


def test_tomorrow_is_linked_from_today_and_curated_ahead(client: FlaskClient, data: Path) -> None:
    today = page(client, "/")

    tomorrow = text(page(client, f"/day/{TOMORROW}"))
    rerolled = client.post(f"/day/{TOMORROW}/reroll", headers=SAME_SITE)

    assert f'<a class="text-button" href="/day/{TOMORROW}">See tomorrow\'s outfits</a>' in today
    assert day_title(TOMORROW, TODAY) in tomorrow
    assert tomorrow.count("Wear this") == 3
    assert "Show new outfits" in tomorrow
    assert rerolled.location == f"/day/{TOMORROW}"
    assert "Here are three new outfits. Undo" in text(page(client, rerolled.location))
    assert build_app(data).suggestions.get(TOMORROW) is not None


def test_a_small_wardrobe_shows_its_few_outfits_on_any_day_and_names_the_day(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.delenv("BFL_API_KEY", raising=False)
    folder = stocked(tmp_path / "data", "tee", "sweater", "jeans", "sneakers")
    lived(folder, YESTERDAY, wore=2)
    client = create_app(folder).test_client()
    seen_all = "You have seen every outfit your wardrobe makes for tomorrow."

    past = text(page(client, f"/day/{YESTERDAY}"))
    ahead = text(page(client, f"/day/{TOMORROW}"))
    refused = client.post(f"/day/{TOMORROW}/reroll", headers=SAME_SITE)

    assert "Outfit 2 of 2" in past
    assert "Worn yesterday" in past
    assert "Your wardrobe makes" not in past
    assert "every outfit" not in past
    assert "Outfit 2 of 2" in ahead
    assert "Your wardrobe makes only 2 outfits for tomorrow." in ahead
    assert seen_all in ahead
    assert text(page(client, refused.location)).count(seen_all) == 2


def test_a_wardrobe_that_makes_no_outfit_names_the_day_it_was_opened_for(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.delenv("BFL_API_KEY", raising=False)
    folder = stocked(tmp_path / "data", "tee", "sneakers")

    ahead = text(page(create_app(folder).test_client(), f"/day/{TOMORROW}"))

    assert "Not enough clothes yet" in ahead
    assert "Your wardrobe makes no outfit for tomorrow." in ahead


def test_a_date_in_the_query_opens_that_day(client: FlaskClient) -> None:
    response = client.get(f"/?date={YESTERDAY}")

    assert (response.status_code, response.location) == (302, f"/day/{YESTERDAY}")


@pytest.mark.parametrize("url", ["/day/2026-02-30", "/day/yesterday", "/?date=soon"])
def test_a_date_that_is_not_one_is_not_found(client: FlaskClient, url: str) -> None:
    assert client.get(url).status_code == 404


def test_history_lists_the_past_days_latest_first_with_what_was_worn(
    client: FlaskClient, data: Path
) -> None:
    earlier = TODAY - timedelta(days=3)
    offered = lived(data, earlier, wore=2)
    lived(data, YESTERDAY)
    page(client, "/")

    shown = page(client, "/history")

    days = re.findall(r'<li><a href="/day/([\d-]+)">', shown)
    assert days == [YESTERDAY.isoformat(), earlier.isoformat()]
    assert f"{day_title(YESTERDAY, TODAY)} Nothing marked as worn" in text(shown)
    assert f"{day_title(earlier, TODAY)} {', '.join(offered[1])}" in text(shown)
    assert '<a href="/history" aria-current="page">History</a>' in shown


def test_history_without_past_days_says_so(client: FlaskClient) -> None:
    assert "No past days yet." in text(page(client, "/history"))


def test_earlier_outfits_of_a_day_show_the_pictures_drawn_of_them(
    client: FlaskClient, data: Path
) -> None:
    lived(data, YESTERDAY)
    app = build_app(data)
    keys = [outfit.key for outfit in app.day_view(YESTERDAY).outfits]
    (data / "images").mkdir()
    (data / "images" / f"{keys[0]}.jpg").write_bytes(JPEG)
    dataclasses.replace(app.reroll_day, clock=FixedClock(YESTERDAY))(YESTERDAY)

    day = text(page(client, f"/day/{YESTERDAY}"))
    earlier = page(client, f"/day/{YESTERDAY}/earlier")

    assert "Show earlier outfits (3)" in day
    assert "Earlier outfits yesterday" in text(earlier)
    assert f'<img class="picture" src="/images/{keys[0]}"' in earlier
    assert text(earlier).count("I wore this") == 3
