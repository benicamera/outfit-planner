"""Today in a browser, on a wide screen and on a phone."""

from __future__ import annotations

import json
import re
from collections import Counter
from collections.abc import Generator
from contextlib import contextmanager
from datetime import date
from pathlib import Path

import pytest
from playwright.sync_api import Locator, Page, expect

from outfit_planner.adapters.inbound.web.format import long_date, short_date
from outfit_planner.bootstrap import build_app
from tests.adapters.fake_bfl import API_KEY, running
from tests.ui.conftest import PHONE, picture, serving

pytestmark = pytest.mark.ui

DRAWING = "Your picture is being drawn. It takes a few minutes."
TWO_OUTFITS = (
    "Your wardrobe makes only 2 outfits for today. Add one more piece of clothing"
    " (not an accessory) to get three."
)
SEEN_ALL = "You have seen every outfit your wardrobe makes for today."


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


def test_a_phone_shows_the_outfits_side_by_side_as_full_screens(site: str, phone: Page) -> None:
    phone.goto(site)

    expect(phone.locator(".picker")).to_be_hidden()
    expect(phone.get_by_text(short_date(date.today())).first).to_be_visible()
    sections = phone.locator("section.outfit")
    expect(sections).to_have_count(3)
    boxes = [section.bounding_box() or {} for section in sections.all()]
    assert [box.get("y") for box in boxes] == [0, 0, 0]
    assert [box.get("x") for box in boxes] == [0, PHONE["width"], 2 * PHONE["width"]]
    for number, items in enumerate(outfits(phone), start=1):
        section = sections.nth(number - 1)
        section.scroll_into_view_if_needed()
        expect(section).to_be_in_viewport(ratio=0.95)
        assert (section.bounding_box() or {}).get("height") == PHONE["height"]
        expect(section.get_by_role("heading", name=f"Outfit {number} of 3")).to_be_visible()
        expect(section.locator(".items li")).to_have_text(items)
        expect(section.get_by_role("button", name="Wear this")).to_be_visible()


@contextmanager
def finger_down(page: Page, start: float, end: float) -> Generator[None]:
    """Drags a finger across the picture from x `start` to x `end` and holds it there until
    the block ends, so the outfits are caught halfway through the swipe."""
    cdp = page.context.new_cdp_session(page)
    y = PHONE["height"] * 0.35

    def send(kind: str, x: float | None = None) -> None:
        points = [] if x is None else [{"x": x, "y": y}]
        message = {"type": kind, "touchPoints": points}
        cdp.send("Input.dispatchTouchEvent", message)  # pyright: ignore[reportUnknownMemberType]

    send("touchStart", start)
    for step in range(1, 11):
        send("touchMove", start + (end - start) * step / 10)
    page.evaluate("() => new Promise(r => requestAnimationFrame(() => requestAnimationFrame(r)))")
    try:
        yield
    finally:
        send("touchEnd")


FIXED_PARTS = {
    "date": ".short-date",
    "weather": ".overlay-row p:not(.short-date)",
    "wardrobe": ".overlay-row a",
    "new outfits": "button.side-action",
    "wore other": "a.side-action",
    "progress bar": ".progress",
    "wear this": ".wear",
}
"""What looks the same for every outfit, so a swipe must leave it where it is."""


def fixed_boxes(page: Page) -> dict[str, list[dict[str, float]]]:
    """Where each fixed part is on the screen: one box each, if exactly one copy shows."""
    return page.evaluate(
        """parts => Object.fromEntries(Object.entries(parts).map(([name, selector]) => [
            name,
            [...document.querySelectorAll(selector)]
                .filter(e => e.checkVisibility({ visibilityProperty: true }))
                .map(e => e.getBoundingClientRect())
                .filter(r => r.right > 0 && r.left < innerWidth)
                .filter(r => r.bottom > 0 && r.top < innerHeight)
                .map(r => ({ x: r.x, y: r.y, width: r.width, height: r.height })),
        ]))""",
        FIXED_PARTS,
    )


def test_swiping_moves_only_the_picture_the_items_and_the_marked_bar(
    site: str, phone: Page
) -> None:
    phone.goto(site)
    first = phone.locator("#outfit-1")
    resting = fixed_boxes(phone)
    assert all(len(found) == 1 for found in resting.values()), resting
    picture = (first.locator(".art").bounding_box() or {})["x"]
    items = (first.locator(".items").bounding_box() or {})["x"]

    with finger_down(phone, start=260, end=140):
        assert (first.locator(".art").bounding_box() or {})["x"] < picture - 50
        assert (first.locator(".items").bounding_box() or {})["x"] < items - 50
        assert fixed_boxes(phone) == resting

    phone.goto(site)
    with finger_down(phone, start=360, end=40):
        pass

    second = phone.locator("#outfit-2")
    expect(second.locator(".items")).to_be_in_viewport(ratio=1)
    expect(second.get_by_role("button", name="Wear this")).to_be_visible()
    assert fixed_boxes(phone) == resting
    marked = second.locator(".progress span")
    expect(marked.nth(1)).to_have_class("on")
    expect(second.locator(".progress")).to_be_visible()


def test_wearing_an_outfit_marks_it_and_ends_new_outfits(site: str, desktop: Page) -> None:
    desktop.goto(site)
    desktop.get_by_role("link", name="Show outfit 2").click()

    desktop.get_by_role("button", name="Wear this").click()

    expect(desktop.get_by_role("heading", name="Outfit 2 of 3")).to_be_visible()
    expect(desktop.get_by_text("Worn today")).to_be_visible()
    expect(desktop.get_by_role("button", name="Wear this")).to_have_count(0)
    expect(desktop.get_by_role("link", name="Show outfit 2, worn today")).to_be_visible()
    expect(desktop.get_by_role("button", name="Show new outfits")).to_be_disabled()
    expect(desktop.get_by_text("New outfits are available until you wear one.")).to_be_visible()


def test_wearing_an_outfit_on_a_phone_keeps_it_on_screen(site: str, phone: Page) -> None:
    phone.goto(site)
    second = phone.locator("#outfit-2")
    second.scroll_into_view_if_needed()

    second.get_by_role("button", name="Wear this").click()

    expect(second.get_by_text("Worn today")).to_be_in_viewport()
    expect(phone.locator(".stay").get_by_role("button", name="New outfits")).to_be_disabled()


def undo(page: Page) -> Locator:
    return page.locator(".notice").get_by_role("button", name="Undo")


def test_wearing_an_outfit_is_undone_from_its_notice(site: str, desktop: Page) -> None:
    desktop.goto(site)
    desktop.get_by_role("link", name="Show outfit 2").click()
    desktop.get_by_role("button", name="Wear this").click()
    expect(desktop.get_by_text("You are wearing outfit 2 today.")).to_be_visible()

    undo(desktop).click()

    expect(desktop.get_by_text("Nothing is marked as worn today.")).to_be_visible()
    expect(undo(desktop)).to_have_count(0)
    expect(shown(desktop).get_by_role("heading", name="Outfit 2 of 3")).to_be_visible()
    expect(shown(desktop).get_by_role("button", name="Wear this")).to_be_visible()
    expect(desktop.get_by_role("button", name="Show new outfits")).to_be_enabled()


def test_on_a_phone_an_undone_choice_keeps_its_outfit_on_screen(site: str, phone: Page) -> None:
    phone.goto(site)
    second = phone.locator("#outfit-2")
    second.scroll_into_view_if_needed()
    second.get_by_role("button", name="Wear this").click()
    expect(undo(phone)).to_be_in_viewport()

    undo(phone).click()

    expect(phone.get_by_text("Nothing is marked as worn today.")).to_be_visible()
    expect(second.get_by_role("button", name="Wear this")).to_be_in_viewport()
    expect(phone.locator(".stay").get_by_role("button", name="New outfits")).to_be_enabled()


def test_on_a_phone_new_outfits_are_undone_from_their_notice(site: str, phone: Page) -> None:
    phone.goto(site)
    before = outfits(phone)
    phone.locator(".stay").get_by_role("button", name="New outfits").click()
    expect(phone.get_by_text("Here are three new outfits.")).to_be_visible()
    assert outfits(phone) != before

    undo(phone).click()

    expect(phone.get_by_text("The outfits from before are back.")).to_be_visible()
    assert outfits(phone) == before


def test_three_new_outfits_replace_the_ones_shown(site: str, desktop: Page) -> None:
    desktop.goto(site)
    before = outfits(desktop)

    desktop.get_by_role("button", name="Show new outfits").click()

    expect(desktop.get_by_role("link", name="Show earlier outfits (3)")).to_be_visible()
    after = outfits(desktop)
    assert len(after) == 3
    assert not {tuple(items) for items in after} & {tuple(items) for items in before}
    desktop.get_by_role("link", name="Show earlier outfits (3)").click()
    for items in before:
        expect(desktop.get_by_text(", ".join(items), exact=True)).to_be_visible()


def test_a_picture_being_drawn_appears_once_it_is_stored(data: Path, desktop: Page) -> None:
    with running() as bfl:
        bfl.statuses = ["Ready"]
        bfl.image = picture(7, ".jpg")
        (data / "settings.json").write_text(json.dumps({"imaging": {"endpoint": bfl.base_url}}))
        with serving(data, BFL_API_KEY=API_KEY, no_proxy="*") as site:
            desktop.clock.install()
            desktop.goto(site)
            expect(shown(desktop).get_by_text(DRAWING)).to_be_visible()

            desktop.clock.run_for(10_000)

            drawn = desktop.get_by_role("img", name=re.compile(r"^Outfit 1: "))
            expect(drawn).to_be_visible()
            expect(desktop.get_by_text(DRAWING)).to_have_count(0)
            assert drawn.evaluate("img => img.decode().then(() => img.naturalWidth)") == 32
            assert len(bfl.submitted) == 3


def test_reloading_today_does_not_submit_a_moderated_picture_again(
    data: Path, desktop: Page
) -> None:
    with running() as bfl:
        bfl.statuses = ["Content Moderated"]
        (data / "settings.json").write_text(json.dumps({"imaging": {"endpoint": bfl.base_url}}))
        with serving(data, BFL_API_KEY=API_KEY, no_proxy="*") as site:
            desktop.clock.install()
            desktop.goto(site)
            desktop.clock.run_for(10_000)
            expect(desktop.locator('.art[data-state="rendering"]')).to_have_count(0)

            for _ in range(6):
                desktop.reload()

            expect(shown(desktop).get_by_text("Your picture could not be drawn.")).to_be_visible()
            assert len(bfl.submitted) == 3


def lose_a_photo(data: Path) -> int:
    """Curates today and deletes the photo of an item that only one outfit has. Returns the
    number of that outfit."""
    app = build_app(data)
    app.curate_day(date.today())
    outfits = app.day_view(date.today()).outfits
    count = Counter(item.id for outfit in outfits for item in outfit.items)
    lost = next(item for outfit in outfits for item in outfit.items if count[item.id] == 1)
    for photo in (data / "photos").glob(f"{lost.photo}.*"):
        photo.unlink()
    return next(outfit.number for outfit in outfits if lost in outfit.items)


def test_a_picture_that_cannot_be_drawn_does_not_hold_up_the_others(
    data: Path, desktop: Page
) -> None:
    broken = lose_a_photo(data)
    with running() as bfl:
        bfl.statuses = ["Ready"]
        bfl.image = picture(7, ".jpg")
        (data / "settings.json").write_text(json.dumps({"imaging": {"endpoint": bfl.base_url}}))
        with serving(data, BFL_API_KEY=API_KEY, no_proxy="*") as site:
            desktop.clock.install()
            desktop.goto(f"{site}/?outfit={broken}")
            expect(shown(desktop).get_by_text("Your picture could not be drawn.")).to_be_visible()

            desktop.clock.run_for(10_000)

            # two pictures, each shown in its outfit and in the picker
            expect(desktop.locator('.art[data-state="ready"]')).to_have_count(4)
            expect(shown(desktop).get_by_text("Your picture could not be drawn.")).to_be_visible()
            assert len(bfl.submitted) == 2


def test_an_outfit_that_was_not_suggested_is_recorded(site: str, desktop: Page) -> None:
    desktop.goto(site)
    desktop.get_by_role("link", name="I wore something else").click()

    desktop.get_by_label("Top", exact=True).select_option(label="Grey sweater")
    desktop.get_by_label("Bottom", exact=True).select_option(label="Dark jeans")
    desktop.get_by_label("Shoes", exact=True).select_option(label="Leather boots")
    desktop.get_by_label("Red scarf", exact=True).check()
    desktop.get_by_role("button", name="Save what I wore").click()

    worn = "You wore something else today: Grey sweater, Dark jeans, Leather boots, Red scarf."
    expect(shown(desktop).get_by_text(worn)).to_be_visible()
    expect(desktop.get_by_role("button", name="Show new outfits")).to_be_disabled()


@pytest.fixture
def two_outfits(data: Path) -> Generator[str]:
    """The wardrobe without the items that make more than two outfits: two tops, the jeans
    and the sneakers."""
    app = build_app(data)
    for item in app.wardrobe.active_items():
        if item.details.name in {"Linen shorts", "Summer dress", "Rain coat", "Leather boots"}:
            app.retire_item(item.id)
    with serving(data) as address:
        yield address


def test_a_wardrobe_of_two_outfits_shows_both_and_what_to_add(
    two_outfits: str, desktop: Page
) -> None:
    desktop.goto(two_outfits)

    expect(desktop.get_by_role("link", name=re.compile(r"^Show outfit \d$"))).to_have_count(2)
    expect(shown(desktop).get_by_role("heading", name="Outfit 1 of 2")).to_be_visible()
    expect(desktop.locator(".day").get_by_text(TWO_OUTFITS)).to_be_visible()
    expect(desktop.get_by_role("button", name="Show new outfits")).to_be_disabled()
    expect(desktop.get_by_text(SEEN_ALL)).to_be_visible()


def test_on_a_phone_what_to_add_stays_above_the_pictures(two_outfits: str, phone: Page) -> None:
    phone.goto(two_outfits)

    sections = phone.locator("section.outfit")
    expect(sections).to_have_count(2)
    note = phone.locator(".stay").get_by_text(TWO_OUTFITS)
    expect(note).to_be_visible()
    for section in sections.all():
        section.scroll_into_view_if_needed()
        note_box, art_box = note.bounding_box(), section.locator(".art").bounding_box()
        assert note_box and art_box
        assert note_box["y"] + note_box["height"] <= art_box["y"]
    expect(phone.locator(".stay").get_by_role("button", name="New outfits")).to_be_disabled()
