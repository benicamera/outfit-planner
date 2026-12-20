"""Signing in with the app's password, and pages that load nothing their policy refuses."""

from __future__ import annotations

from datetime import date
from pathlib import Path

import pytest
from playwright.sync_api import ConsoleMessage, Page, expect

from tests.ui.conftest import serving

pytestmark = pytest.mark.ui

PASSWORD = "correct horse battery staple"


def test_with_a_password_the_page_asked_for_opens_once_it_is_given(data: Path, phone: Page) -> None:
    with serving(data, OUTFIT_PLANNER_PASSWORD=PASSWORD) as site:
        phone.goto(f"{site}/wardrobe")
        expect(phone.get_by_role("heading", name="Sign in")).to_be_visible()
        expect(phone.get_by_role("navigation")).to_have_count(0)

        phone.get_by_label("Password").fill("guess")
        phone.get_by_role("button", name="Sign in").click()
        expect(phone.get_by_role("alert")).to_have_text("That is not the password.")

        phone.get_by_label("Password").fill(PASSWORD)
        phone.get_by_role("button", name="Sign in").click()
        expect(phone.get_by_role("heading", name="Wardrobe")).to_be_visible()

        phone.goto(f"{site}/settings")
        phone.get_by_role("button", name="Sign out").click()
        expect(phone.get_by_role("heading", name="Sign in")).to_be_visible()


def test_no_page_loads_anything_its_policy_refuses(site: str, desktop: Page) -> None:
    errors: list[str] = []

    def keep(message: ConsoleMessage) -> None:
        if message.type == "error":
            errors.append(message.text)

    desktop.on("console", keep)
    wore = f"/day/{date.today().isoformat()}/wore"
    for path in ["/", wore, "/history", "/wardrobe", "/wardrobe/new", "/settings"]:
        desktop.goto(f"{site}{path}")
        desktop.wait_for_load_state("networkidle")

    assert errors == []
