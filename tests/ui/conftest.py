"""Browser tests: each starts `outfit-planner serve` on a data folder with a wardrobe in it
and drives it with Playwright's Chromium. Without a Chromium they skip."""

from __future__ import annotations

import os
import socket
import subprocess
import sys
import time
from collections.abc import Generator, Iterator
from contextlib import contextmanager
from pathlib import Path

import cv2
import numpy as np
import pytest
from playwright.sync_api import Browser, Error, Page, ViewportSize, sync_playwright

from outfit_planner.application.ports import Image
from outfit_planner.bootstrap import build_app
from outfit_planner.config import Settings, save_settings
from outfit_planner.domain.wardrobe import Category, DressCode, ItemDetails, WashCycle

INSTALLED_CHROMIUM = "/opt/pw-browsers/chromium"
"""A Chromium installed apart from Playwright's own, as in the cloud sessions."""
DESKTOP = ViewportSize(width=1280, height=900)
PHONE = ViewportSize(width=390, height=844)
WARDROBE = [
    ("Grey sweater", Category.TOP, 4, None),
    ("White tee", Category.TOP, 1, WashCycle(wears=2, days=2)),
    ("Dark jeans", Category.BOTTOM, 3, None),
    ("Linen shorts", Category.BOTTOM, 1, None),
    ("Summer dress", Category.ONE_PIECE, 2, None),
    ("Rain coat", Category.OUTERWEAR, 4, None),
    ("Leather boots", Category.SHOES, 4, None),
    ("White sneakers", Category.SHOES, 2, None),
    ("Red scarf", Category.ACCESSORY, 3, None),
]
"""In the order the wardrobe lists them. The curator suggests no accessories."""


def picture(shade: int, kind: str = ".png") -> bytes:
    ok, data = cv2.imencode(kind, np.full((32, 32, 3), shade * 16, dtype=np.uint8))
    assert ok
    return data.tobytes()


@pytest.fixture(scope="session")
def browser() -> Iterator[Browser]:
    with sync_playwright() as playwright:
        try:
            chromium = playwright.chromium.launch()
        except Error:
            try:
                chromium = playwright.chromium.launch(executable_path=INSTALLED_CHROMIUM)
            except Error:
                pytest.skip("no Chromium: run `uv run playwright install chromium`")
        yield chromium
        chromium.close()


@pytest.fixture
def data(tmp_path: Path) -> Path:
    """A data folder that has been set up: default settings and the wardrobe."""
    folder = tmp_path / "data"
    app = build_app(folder)
    for shade, (name, category, warmth, wash) in enumerate(WARDROBE):
        details = ItemDetails(name, category, warmth, frozenset({DressCode.CASUAL}), wash=wash)
        app.add_item(details, Image(picture(shade), "image/png"))
    save_settings(folder / "settings.json", Settings())
    return folder


@contextmanager
def serving(data: Path, **env: str) -> Generator[str]:
    """Runs `outfit-planner serve` on a free port and yields its address."""
    with socket.socket() as probe:
        probe.bind(("127.0.0.1", 0))
        port = probe.getsockname()[1]
    environment = {name: value for name, value in os.environ.items() if name != "BFL_API_KEY"}
    command = [sys.executable, "-m", "outfit_planner", "--data-dir", str(data), "serve"]
    server = subprocess.Popen(
        [*command, "--port", str(port)],
        env=environment | env,
        stdout=subprocess.DEVNULL,
        stderr=subprocess.DEVNULL,
    )
    try:
        _wait_for(server, port)
        yield f"http://127.0.0.1:{port}"
    finally:
        server.terminate()
        server.wait(timeout=10)


def _wait_for(server: subprocess.Popen[bytes], port: int) -> None:
    deadline = time.monotonic() + 20
    while time.monotonic() < deadline:
        assert server.poll() is None, "outfit-planner serve stopped"
        try:
            socket.create_connection(("127.0.0.1", port), timeout=1).close()
            return
        except OSError:
            time.sleep(0.05)
    raise AssertionError("outfit-planner serve did not answer")


@pytest.fixture
def site(data: Path) -> Iterator[str]:
    with serving(data) as address:
        yield address


@pytest.fixture
def desktop(browser: Browser) -> Iterator[Page]:
    context = browser.new_context(viewport=DESKTOP)
    yield context.new_page()
    context.close()


@pytest.fixture
def phone(browser: Browser) -> Iterator[Page]:
    context = browser.new_context(viewport=PHONE, is_mobile=True, has_touch=True)
    yield context.new_page()
    context.close()
