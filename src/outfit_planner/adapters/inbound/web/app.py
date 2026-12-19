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
from urllib.parse import urlsplit

from flask import Flask, abort, flash, redirect, render_template, request, url_for
from werkzeug import Response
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
from outfit_planner.application.wardrobe import item_order
from outfit_planner.bootstrap import App, build_app
from outfit_planner.domain.errors import (
    AlreadyWorn,
    DayNotFound,
    DomainError,
    ItemNotFound,
    NotEnoughOutfits,
)
from outfit_planner.domain.outfit import OutfitKey
from outfit_planner.domain.wardrobe import Category, ItemId, PhotoRef

logger = logging.getLogger(__name__)

LOOPBACK = ["localhost", "127.0.0.1", "::1"]
"""The host names a browser on this machine uses. Requests naming any other host are refused,
so a web page cannot reach the app through a domain name that points at this machine."""
WILDCARDS = {"", "0.0.0.0", "::"}
HASH = re.compile(r"[0-9a-f]{64}")
IMMUTABLE = "public, max-age=31536000, immutable"
REFUSALS: dict[type[DomainError], str] = {
    AlreadyWorn: "You have worn an outfit today, so there are no new ones to show.",
    NotEnoughOutfits: "Your wardrobe has no three new outfits left for today.",
    DayNotFound: "Today's outfits are not ready yet. Open Today first.",
    ItemNotFound: "One of those items is not in your wardrobe.",
}
"""Refusals whose domain message is not meant for the user; the rest are shown as they are."""
WORN_FIELDS = [
    (Category.TOP, "Top", False),
    (Category.BOTTOM, "Bottom", False),
    (Category.ONE_PIECE, "One-piece", False),
    (Category.OUTERWEAR, "Outerwear", False),
    (Category.SHOES, "Shoes", False),
    (Category.ACCESSORY, "Accessories", True),
]
"""The fields of the form for an outfit that was not suggested, and whether each takes
several items."""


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

    @web.before_request
    def same_origin() -> None:
        """Refuses a form sent from another site: a browser names the page it came from."""
        if request.method == "POST":
            source = request.headers.get("Origin") or request.headers.get("Referer") or ""
            if urlsplit(source).netloc != request.host:
                abort(403)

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

    @web.post("/wear/<int:number>")
    @locked
    def wear(number: int) -> Response:
        try:
            app.choose_outfit(app.clock.today(), number - 1)
        except DomainError as error:
            flash(_refusal(error))
        return redirect(url_for("today", outfit=number, _anchor=f"outfit-{number}"))

    @web.post("/reroll")
    @locked
    def reroll() -> Response:
        day = app.clock.today()
        try:
            app.reroll_day(day)
        except DomainError as error:
            flash(_refusal(error))
        else:
            _start_renders(app, day)
        return redirect(url_for("today"))

    @web.get("/wore")
    @locked
    def wore() -> str:
        suggestion = app.suggestions.get(app.clock.today())
        worn = suggestion.worn if suggestion else None
        return _wore_form(app, set(worn.item_ids) if worn else set())

    @web.post("/wore")
    @locked
    def record_wore() -> Response | tuple[str, int]:
        day = app.clock.today()
        item_ids = [ItemId(value) for value in request.form.getlist("item") if value]
        try:
            app.curate_day(day)
            app.record_worn_outfit(day, item_ids)
        except DomainError as error:
            return _wore_form(app, set(item_ids), _refusal(error)), 400
        return redirect(url_for("today"))

    @web.get("/earlier")
    @locked
    def earlier() -> Response | str:
        try:
            view = app.day_view(app.clock.today())
        except DayNotFound:
            return redirect(url_for("today"))
        return render_template("earlier.html", page="today", view=view)

    @web.get("/images/status")
    @locked
    def image_states() -> dict[str, str]:
        """Each of today's pictures as ready, rendering or waiting, after storing those that
        are done. The page asks while a picture is being drawn; nothing here waits."""
        app.collect_images()
        try:
            view = app.day_view(app.clock.today())
        except DayNotFound:
            return {}
        return {outfit.key: outfit.image.value for outfit in view.outfits}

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


def _refusal(error: DomainError) -> str:
    for kind, text in REFUSALS.items():
        if isinstance(error, kind):
            return text
    text = str(error)
    return text[:1].upper() + text[1:] + "."


def _wore_form(app: App, selected: set[ItemId], error: str | None = None) -> str:
    active = sorted(app.wardrobe.active_items(), key=item_order)
    fields = [
        (label, items, several)
        for category, label, several in WORN_FIELDS
        if (items := [item for item in active if item.category == category])
    ]
    return render_template("wore.html", page="today", fields=fields, selected=selected, error=error)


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
