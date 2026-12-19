"""The settings page in a browser: saving a setting and a secret, and a refused form."""

from __future__ import annotations

from pathlib import Path

import pytest
from playwright.sync_api import Page, expect

from outfit_planner.config import load_settings

pytestmark = pytest.mark.ui

KEY = "bfl-secret-key-123"


def test_settings_and_secrets_are_saved_from_the_page(site: str, data: Path, desktop: Page) -> None:
    desktop.goto(site)
    desktop.get_by_role("link", name="Settings").click()
    desktop.get_by_label("Latitude").fill("52.52")
    desktop.get_by_label("Longitude").fill("13.41")
    desktop.get_by_label("Time zone").fill("Europe/Berlin")
    desktop.get_by_label("BFL API key").fill(KEY)

    desktop.get_by_role("button", name="Save settings").click()

    expect(desktop.get_by_text("Saved your settings.")).to_be_visible()
    expect(desktop.get_by_label("Time zone")).to_have_value("Europe/Berlin")
    expect(desktop.get_by_label("BFL API key")).to_have_value("")
    expect(desktop.get_by_text("Currently saved in the data folder.")).to_be_visible()
    assert load_settings(data / "settings.json").location is not None
    assert (data / "bfl_api_key").read_text().strip() == KEY
    assert KEY not in desktop.content()


def test_a_refused_form_says_why_and_keeps_what_was_typed(site: str, desktop: Page) -> None:
    desktop.goto(f"{site}/settings")
    desktop.get_by_text("Curation").click()
    desktop.get_by_label("Rain counts from (%)").fill("150")

    desktop.get_by_role("button", name="Save settings").click()

    expect(desktop.get_by_role("alert")).to_contain_text("Rain counts from (%) is a percentage")
    expect(desktop.get_by_label("Rain counts from (%)")).to_have_value("150")
