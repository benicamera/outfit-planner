"""The wardrobe in a browser: filtering, adding, editing, washing, retiring and restoring
items."""

from __future__ import annotations

from datetime import date, timedelta
from pathlib import Path

import pytest
from playwright.sync_api import Dialog, Locator, Page, expect

from outfit_planner.adapters.inbound.web.format import short_date
from tests.builders import oversized_png
from tests.ui.conftest import WARDROBE, picture

pytestmark = pytest.mark.ui


def names(page: Page) -> Locator:
    return page.locator("article h2")


def card(page: Page, name: str) -> Locator:
    return page.locator("article").filter(has=page.get_by_role("heading", name=name))


def answer(page: Page, accept: bool) -> list[str]:
    """Answers the page's next question and keeps what it asked."""
    asked: list[str] = []

    def reply(dialog: Dialog) -> None:
        asked.append(dialog.message)
        if accept:
            dialog.accept()
        else:
            dialog.dismiss()

    page.once("dialog", reply)
    return asked


def test_the_wardrobe_filters_by_type_and_by_the_wash(site: str, desktop: Page) -> None:
    desktop.goto(f"{site}/wardrobe")

    expect(desktop.get_by_text("9 items.", exact=True)).to_be_visible()
    expect(names(desktop)).to_have_text([name for name, *_ in WARDROBE])

    desktop.get_by_role("link", name="Shoes").click()

    expect(names(desktop)).to_have_text(["Leather boots", "White sneakers"])
    expect(desktop.get_by_role("link", name="Shoes")).to_have_attribute("aria-current", "true")
    desktop.get_by_role("link", name="In the wash").click()
    expect(desktop.get_by_text("No items here.")).to_be_visible()


def test_an_item_added_with_its_photo_shows_in_the_wardrobe(
    site: str, desktop: Page, tmp_path: Path
) -> None:
    photo = tmp_path / "shirt.png"
    photo.write_bytes(picture(12))
    desktop.goto(f"{site}/wardrobe")
    desktop.get_by_role("link", name="Add an item").click()

    desktop.get_by_label("Photo", exact=True).set_input_files(photo)
    desktop.get_by_label("Name", exact=True).fill("Blue shirt")
    desktop.get_by_label("Kind", exact=True).select_option(label="Top")
    desktop.get_by_label("Smart casual", exact=True).check()
    desktop.get_by_label("Colours", exact=True).fill("blue, white")
    desktop.get_by_role("button", name="Add item").click()

    expect(desktop.get_by_text("Added Blue shirt.")).to_be_visible()
    expect(desktop.get_by_text("10 items.", exact=True)).to_be_visible()
    shirt = card(desktop, "Blue shirt")
    expect(shirt.get_by_text("Top. Warmth 3 of 5. Smart casual.")).to_be_visible()
    shown = shirt.get_by_role("img", name="Photo of Blue shirt")
    assert shown.evaluate("img => img.decode().then(() => img.naturalWidth)") == 32


def test_a_photo_too_large_to_decode_is_refused_on_the_form(
    site: str, desktop: Page, tmp_path: Path
) -> None:
    photo = tmp_path / "shirt.png"
    photo.write_bytes(oversized_png())
    desktop.goto(f"{site}/wardrobe/new")

    desktop.get_by_label("Photo", exact=True).set_input_files(photo)
    desktop.get_by_label("Name", exact=True).fill("Blue shirt")
    desktop.get_by_label("Kind", exact=True).select_option(label="Top")
    desktop.get_by_label("Smart casual", exact=True).check()
    desktop.get_by_role("button", name="Add item").click()

    refusal = "The photo has more than 64 megapixels; save a smaller copy."
    expect(desktop.get_by_role("alert")).to_have_text(refusal)
    expect(desktop.get_by_label("Name", exact=True)).to_have_value("Blue shirt")
    desktop.goto(f"{site}/wardrobe")
    expect(desktop.get_by_text("9 items.", exact=True)).to_be_visible()


def test_an_item_marked_as_washed_is_in_the_wash_until_its_last_day(
    site: str, desktop: Page
) -> None:
    desktop.goto(f"{site}/wardrobe")
    tee = card(desktop, "White tee")

    tee.get_by_role("button", name="Mark as washed").click()

    expect(desktop.get_by_text("Marked White tee as washed.")).to_be_visible()
    last_day = short_date(date.today() + timedelta(days=1))
    expect(tee.get_by_text(f"In the wash until {last_day}")).to_be_visible()
    expect(desktop.get_by_text("9 items. 1 is in the wash.")).to_be_visible()
    desktop.get_by_role("link", name="In the wash").click()
    expect(names(desktop)).to_have_text(["White tee"])


def test_retiring_an_item_asks_first_and_then_removes_it(site: str, desktop: Page) -> None:
    desktop.goto(f"{site}/wardrobe")
    scarf = card(desktop, "Red scarf")
    question = "Retire Red scarf? It will not be suggested again."

    declined = answer(desktop, accept=False)
    scarf.get_by_role("button", name="Retire").click()
    desktop.wait_for_load_state("networkidle")

    assert declined == [question]
    expect(scarf).to_be_visible()

    accepted = answer(desktop, accept=True)
    scarf.get_by_role("button", name="Retire").click()

    expect(desktop.get_by_text("Retired Red scarf. Past days still show it.")).to_be_visible()
    assert accepted == [question]
    expect(desktop.get_by_text("8 items.", exact=True)).to_be_visible()
    expect(names(desktop)).to_have_text([name for name, *_ in WARDROBE[:-1]])


def test_retiring_an_item_is_undone_from_its_notice(site: str, desktop: Page) -> None:
    desktop.goto(f"{site}/wardrobe?type=accessory")
    answer(desktop, accept=True)
    card(desktop, "Red scarf").get_by_role("button", name="Retire").click()
    expect(desktop.get_by_text("No items here.")).to_be_visible()

    desktop.locator(".notice").get_by_role("button", name="Undo").click()

    expect(desktop.get_by_text("Restored Red scarf. It can be suggested again.")).to_be_visible()
    expect(desktop.get_by_role("link", name="Accessories")).to_have_attribute(
        "aria-current", "true"
    )
    expect(names(desktop)).to_have_text(["Red scarf"])


def test_an_item_is_edited_and_its_photo_replaced(site: str, desktop: Page, tmp_path: Path) -> None:
    photo = tmp_path / "tee.png"
    photo.write_bytes(picture(14))
    desktop.goto(f"{site}/wardrobe?type=top")
    old_photo = card(desktop, "White tee").get_by_role("img").get_attribute("src")

    card(desktop, "White tee").get_by_role("link", name="Edit").click()
    expect(desktop.get_by_role("heading", name="Edit White tee")).to_be_visible()
    expect(desktop.get_by_label("Wears before a wash")).to_have_value("2")
    desktop.get_by_label("Name", exact=True).fill("Plain white tee")
    desktop.get_by_label("Warmth", exact=True).select_option("2")
    desktop.get_by_label("New photo", exact=True).set_input_files(photo)
    desktop.get_by_role("button", name="Save changes").click()

    expect(desktop.get_by_text("Saved Plain white tee.")).to_be_visible()
    expect(desktop.get_by_role("link", name="Tops")).to_have_attribute("aria-current", "true")
    tee = card(desktop, "Plain white tee")
    expect(tee.get_by_text("Top. Warmth 2 of 5. Casual.")).to_be_visible()
    assert tee.get_by_role("img").get_attribute("src") != old_photo


def test_a_retired_item_is_restored_from_the_retired_view(site: str, desktop: Page) -> None:
    desktop.goto(f"{site}/wardrobe")
    answer(desktop, accept=True)
    card(desktop, "Red scarf").get_by_role("button", name="Retire").click()
    expect(desktop.get_by_text("8 items.", exact=True)).to_be_visible()

    desktop.get_by_role("link", name="Retired").click()
    expect(names(desktop)).to_have_text(["Red scarf"])
    card(desktop, "Red scarf").get_by_role("button", name="Restore").click()

    expect(desktop.get_by_text("Restored Red scarf. It can be suggested again.")).to_be_visible()
    expect(desktop.get_by_text("Nothing is retired.", exact=False)).to_be_visible()
    desktop.get_by_role("link", name="All").click()
    expect(desktop.get_by_text("9 items.", exact=True)).to_be_visible()
    expect(names(desktop)).to_have_text([name for name, *_ in WARDROBE])
