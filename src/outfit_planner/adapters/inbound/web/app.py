"""The web UI: server-rendered pages over the same use cases as the command line.

Every request that runs a use case holds the data folder's lock, as each CLI command does,
so the scheduled `render` and `collect` runs and the server never write at once. Images
and photos are served without it: their files are written whole and never change.
"""

from __future__ import annotations

import functools
import logging
import re
import secrets
from collections.abc import Callable
from datetime import date
from pathlib import Path

from flask import Flask, Response, abort, render_template, request
from werkzeug.serving import run_simple

from outfit_planner.adapters.inbound.web.format import (
    appointments_sentence,
    long_date,
    names,
    short_date,
    weather_sentence,
    weather_short,
)
from outfit_planner.adapters.outbound.storage.files import folder_lock
from outfit_planner.application.day_view import DayView, ImageState
from outfit_planner.application.ports import Image, ImageGenerationFailed
from outfit_planner.bootstrap import App, build_app
from outfit_planner.domain.errors import NotEnoughOutfits
from outfit_planner.domain.outfit import OutfitKey
from outfit_planner.domain.wardrobe import PhotoRef

logger = logging.getLogger(__name__)

LOOPBACK = ["localhost", "127.0.0.1", "::1"]
"""The host names a browser on this machine uses. Requests naming any other host are refused,
so a web page cannot reach the app through a domain name that points at this machine."""
WILDCARDS = {"", "0.0.0.0", "::"}
HASH = re.compile(r"[0-9a-f]{64}")
IMMUTABLE = "public, max-age=31536000, immutable"


def serve(data_dir: Path, host: str, port: int) -> None:
    """Serves the web UI until interrupted. Bound to all interfaces, it trusts any host name."""
    trusted = None if host in WILDCARDS else [*LOOPBACK, host]
    run_simple(host, port, create_app(data_dir, trusted), threaded=True)


def create_app(data_dir: Path, trusted_hosts: list[str] | None = LOOPBACK) -> Flask:
    with folder_lock(data_dir):
        app = build_app(data_dir)
    web = Flask(__name__)
    web.secret_key = secrets.token_bytes(32)
    web.config["TRUSTED_HOSTS"] = trusted_hosts
    for each in (
        appointments_sentence,
        long_date,
        names,
        short_date,
        weather_sentence,
        weather_short,
    ):
        web.add_template_filter(each)

    @web.context_processor
    def shared() -> dict[str, object]:
        return {"ImageState": ImageState, "renders_images": app.renders_images}

    def locked[**P, R](view: Callable[P, R]) -> Callable[P, R]:
        @functools.wraps(view)
        def run(*args: P.args, **kwargs: P.kwargs) -> R:
            with folder_lock(data_dir):
                return view(*args, **kwargs)

        return run

    @web.get("/")
    @locked
    def today() -> str:
        day = app.clock.today()
        try:
            app.curate_day(day)
        except NotEnoughOutfits:
            return render_template("too_few_items.html", page="today")
        _start_renders(app, day)
        view = app.day_view(day)
        shown = _shown(view, request.args.get("outfit", ""))
        return render_template("today.html", page="today", view=view, shown=shown)

    @web.get("/images/<key>")
    def image(key: str) -> Response:
        found = app.outfit_image(OutfitKey(key)) if HASH.fullmatch(key) else None
        if found is None:
            abort(404)
        return _immutable(found)

    @web.get("/photos/<ref>")
    def photo(ref: str) -> Response:
        if not HASH.fullmatch(ref):
            abort(404)
        try:
            return _immutable(app.photos.get(PhotoRef(ref)))
        except FileNotFoundError:
            abort(404)

    return web


def _start_renders(app: App, day: date) -> None:
    """Starts the renders of the day's images that are missing. A render that does not start
    leaves its outfit with a placeholder; the page still shows."""
    if not app.renders_images:
        return
    try:
        app.render_day_images(day)
    except (ImageGenerationFailed, OSError) as error:
        logger.warning("the images of %s were not started: %s", day, error)


def _shown(view: DayView, asked: str) -> int:
    """The outfit a wide screen shows: the one asked for, else the one worn, else the first."""
    numbers = [outfit.number for outfit in view.outfits]
    if asked.isdigit() and int(asked) in numbers:
        return int(asked)
    return next((outfit.number for outfit in view.outfits if outfit.worn), numbers[0])


def _immutable(image: Image) -> Response:
    """Images and photos are named by a hash of what they show, so a browser keeps them."""
    response = Response(image.data, mimetype=image.media_type)
    response.headers["Cache-Control"] = IMMUTABLE
    response.headers["X-Content-Type-Options"] = "nosniff"
    return response
