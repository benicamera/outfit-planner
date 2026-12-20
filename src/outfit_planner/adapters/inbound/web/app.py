"""The web UI: server-rendered pages over the same use cases as the command line.

Every request that runs a use case holds the data folder's lock, as each CLI command does,
so the scheduled `render` and `collect` runs and the server never write at once. Images
and photos are served without it: their files are written whole and never change.
"""

from __future__ import annotations

import functools
import hmac
import ipaddress
import logging
import re
import secrets
from collections.abc import Callable, Collection, Mapping
from dataclasses import dataclass, replace
from datetime import date, timedelta
from enum import Enum
from pathlib import Path
from urllib.parse import urlsplit

from flask import (
    Flask,
    abort,
    flash,
    get_flashed_messages,
    redirect,
    render_template,
    request,
    session,
    url_for,
)
from werkzeug import Response
from werkzeug.datastructures import FileStorage, MultiDict
from werkzeug.exceptions import InternalServerError
from werkzeug.routing import BaseConverter, ValidationError
from werkzeug.serving import run_simple

from outfit_planner.adapters.inbound.web.format import (
    appointments_sentence,
    day_title,
    dress_code_name,
    for_day,
    item_meta,
    long_date,
    names,
    place_area,
    place_name,
    short_date,
    supply_sentence,
    wardrobe_count,
    weather_sentence,
    weather_short,
    when,
)
from outfit_planner.adapters.inbound.web.settings_form import in_labels, raw_of, sections, values_of
from outfit_planner.adapters.outbound.imaging.shrink import (
    READABLE,
    STORED_MAX_PIXELS,
    UnusablePhoto,
    shrink,
)
from outfit_planner.adapters.outbound.persistence.json_files import CorruptStore
from outfit_planner.adapters.outbound.storage.files import FolderBusy, folder_lock
from outfit_planner.application.day_view import DayView, ImageState
from outfit_planner.application.ports import (
    ApiKeyRefused,
    Image,
    ImageGenerationFailed,
    PhotoUnavailable,
    Place,
    SourceUnavailable,
)
from outfit_planner.application.wardrobe import WardrobeEntry, item_order
from outfit_planner.bootstrap import (
    BFL_API_KEY,
    CALENDAR_URL,
    App,
    Secret,
    bfl_credits,
    build_app,
    check_calendar_url,
    read_secret,
    secret_state,
    store_secret,
)
from outfit_planner.config import Location, Settings, load_settings, parse_settings, save_settings
from outfit_planner.domain.errors import (
    AlreadyWorn,
    DayNotFound,
    DomainError,
    InvalidSettings,
    ItemNotFound,
    NotEnoughOutfits,
    NothingToUndo,
    PastDay,
)
from outfit_planner.domain.outfit import OutfitKey
from outfit_planner.domain.wardrobe import (
    MAX_WARMTH,
    MIN_WARMTH,
    Category,
    ClothingItem,
    DressCode,
    ItemDetails,
    ItemId,
    PhotoRef,
    WashCycle,
)

logger = logging.getLogger(__name__)

PASSWORD = Secret("OUTFIT_PLANNER_PASSWORD", "password")
"""The password the web UI asks for. Serving on any address but this machine's needs one."""
SECURITY_HEADERS = {
    "Content-Security-Policy": "default-src 'self'; img-src 'self' data:; object-src 'none'; "
    "base-uri 'none'; form-action 'self'; frame-ancestors 'none'",
    "X-Frame-Options": "DENY",
    "Referrer-Policy": "same-origin",
    "X-Content-Type-Options": "nosniff",
}
"""Sent with every response: only the app's own files run or load, no other site frames a
page, and only the app's own pages learn where a request came from."""
OPEN_ENDPOINTS = {"login", "sign_in", "static"}
"""What a browser that has not given the password may load: the sign-in page and its files."""
LOCAL_PATH = re.compile(r"/(?!/)[\w/.?=&%-]*", re.ASCII)
"""A page of this app to return to after signing in, never another site."""
OTHER_SITES = {"cross-site", "same-site"}
"""Sec-Fetch-Site values of a request another site started (same-site: another port here)."""
HASH = re.compile(r"[0-9a-f]{64}")
ITEM_ID = re.compile(r"[0-9a-f]{32}")
MAX_UPLOAD = 32 * 1024 * 1024
IMMUTABLE = "public, max-age=31536000, immutable"
REFUSALS: dict[type[DomainError], str] = {
    AlreadyWorn: "You have worn an outfit today, so today's outfits stay as they are.",
    NothingToUndo: "There is nothing to undo.",
    DayNotFound: "That day has no outfits yet. Open its page first.",
    PastDay: "That day is over, so it gets no new outfits.",
    ItemNotFound: "An item you picked is not in your wardrobe.",
}
"""Refusals whose domain message is not meant for the user; the rest are shown as they are."""
REROLLED = {
    1: "Here is the last new outfit.",
    2: "Here are the last two new outfits.",
    3: "Here are three new outfits.",
}
"""The notice after a re-roll, by the outfits it offered. Fewer than three are the last."""
SECRETS = [
    ("bfl_api_key", "BFL API key", "Draws the outfit pictures.", BFL_API_KEY),
    (
        "calendar_url",
        "Calendar feed URL",
        "The private ICS link of your calendar. Anyone who has it can read the calendar.",
        CALENDAR_URL,
    ),
]
"""The secrets the settings page takes: form name, label, hint and where each is kept."""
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


class Step(Enum):
    """The steps that set up a new data folder, in order, named as the page shows them."""

    PLACE = "Your city"
    PICTURES = "Pictures"
    CLOTHES = "Clothes"


class FormError(Exception):
    """A form field that names nothing usable."""


class DateConverter(BaseConverter):
    """A day in an address, written as 2026-12-17; anything else is not found."""

    regex = r"\d{4}-\d{2}-\d{2}"

    def to_python(self, value: str) -> date:
        try:
            return date.fromisoformat(value)
        except ValueError:
            raise ValidationError from None

    def to_url(self, value: date) -> str:
        return value.isoformat()


PLAIN = "message"
"""The flash category of a notice that cannot be undone: Flask's default."""


@dataclass(frozen=True)
class Notice:
    """A message the next page shows once and, when what it reports can be undone, the
    address of the form that undoes it."""

    text: str
    undo: str | None = None


@dataclass(frozen=True)
class Filter:
    """A way to narrow the wardrobe: by category, by being in the wash, or not at all. The
    retired filter shows the retired items instead of the active ones."""

    value: str
    label: str
    category: Category | None = None
    washing: bool = False
    retired: bool = False

    def keeps(self, entry: WardrobeEntry) -> bool:
        if self.washing:
            return entry.in_wash_until is not None
        return self.category is None or entry.item.category is self.category


FILTERS = [
    Filter("", "All"),
    Filter("top", "Tops", Category.TOP),
    Filter("bottom", "Bottoms", Category.BOTTOM),
    Filter("one-piece", "One-pieces", Category.ONE_PIECE),
    Filter("outerwear", "Outerwear", Category.OUTERWEAR),
    Filter("shoes", "Shoes", Category.SHOES),
    Filter("accessory", "Accessories", Category.ACCESSORY),
    Filter("wash", "In the wash", washing=True),
    Filter("retired", "Retired", retired=True),
]


def serve(data_dir: Path, host: str, port: int, other_names: Collection[str] = ()) -> None:
    """Serves the web UI until interrupted. Other devices can reach any address but this
    machine's, so serving there needs the password, and the app then asks for it."""
    password = read_secret(data_dir, PASSWORD)
    if not password and not _loopback(host):
        raise InvalidSettings(
            f"other devices can reach {host}, so the app needs a password there: "
            f"set {PASSWORD.variable} or write it to {data_dir / PASSWORD.filename}"
        )
    app = create_app(data_dir, [host, *other_names], password)
    run_simple(host, port, app, threaded=True)


def create_app(data_dir: Path, host_names: Collection[str] = (), password: str = "") -> Flask:
    """The web UI over a data folder. It answers requests that name this machine by an IP
    address, `localhost` or one of `host_names`, and asks for `password` unless it is empty."""
    with folder_lock(data_dir):
        app = build_app(data_dir)
    web = Flask(__name__)
    settings_file = data_dir / "settings.json"
    known_hosts = {"localhost", *(name.lower() for name in host_names)}
    web.secret_key = secrets.token_bytes(32)
    web.config["SESSION_COOKIE_SAMESITE"] = "Lax"
    web.config["MAX_CONTENT_LENGTH"] = MAX_UPLOAD
    web.url_map.converters["date"] = DateConverter
    for each in (
        appointments_sentence,
        day_title,
        dress_code_name,
        for_day,
        item_meta,
        long_date,
        names,
        place_area,
        place_name,
        short_date,
        supply_sentence,
        wardrobe_count,
        weather_sentence,
        weather_short,
        when,
    ):
        web.add_template_filter(each)

    @web.context_processor
    def shared() -> dict[str, object]:
        today = app.clock.today()
        return {
            "ImageState": ImageState,
            "renders_images": app.renders_images,
            "asks_password": bool(password),
            "notices": _notices,
            "today": today,
            "day_url": functools.partial(_day_url, today=today),
        }

    @web.before_request
    def named_host() -> None:
        """Refuses a request that names another host, so a web page cannot reach the app
        through a domain name that points at this machine. An IP address cannot be such a
        name, so it is answered."""
        name = urlsplit(f"//{request.host}").hostname or ""
        if name not in known_hosts and not _ip_address(name):
            abort(400)

    @web.before_request
    def same_origin() -> None:
        """Refuses what another site asks of the app behind the user's back. Opening Today
        curates the day and starts paid renders, so a picture or script on another site
        must not load it; a link the user follows to the app is still answered. A browser
        says where a request comes from in Sec-Fetch-Site, and names the page a form was
        sent from."""
        if request.headers.get("Sec-Fetch-Site") in OTHER_SITES and not _followed_link():
            abort(403)
        if request.method == "POST":
            source = request.headers.get("Origin") or request.headers.get("Referer") or ""
            if urlsplit(source).netloc != request.host:
                abort(403)

    @web.errorhandler(FolderBusy)
    def busy(error: FolderBusy) -> tuple[str, int, dict[str, str]]:
        return render_template("busy.html", again=_again()), 503, {"Retry-After": "5"}

    @web.errorhandler(500)
    def broken(error: InternalServerError) -> tuple[str, int]:
        """An error no view expected. Flask has logged it to the terminal; a stored file that
        cannot be read is named, so the user can deal with it."""
        cause = error.original_exception
        damaged = str(cause) if isinstance(cause, CorruptStore) else None
        return render_template("error.html", damaged=damaged, again=_again()), 500

    @web.before_request
    def signed_in() -> Response | None:
        """With a password, every page but the sign-in page asks for it first; a page that
        was asked for opens once it is given."""
        if not password or session.get("signed_in") or request.endpoint in OPEN_ENDPOINTS:
            return None
        back = request.full_path.rstrip("?") if request.method == "GET" else None
        return redirect(url_for("login", next=back))

    @web.after_request
    def protect(response: Response) -> Response:
        response.headers.update(SECURITY_HEADERS)
        return response

    def locked[**P, R](view: Callable[P, R]) -> Callable[P, R]:
        @functools.wraps(view)
        def run(*args: P.args, **kwargs: P.kwargs) -> R:
            with folder_lock(data_dir):
                return view(*args, **kwargs)

        return run

    def save_place(form: Mapping[str, str]) -> str:
        """Saves the place a search result names as where the user is, keeping every other
        setting, and rebuilds the app on it. Returns the place's name. Raises
        `InvalidSettings`."""
        nonlocal app
        location = _location(form)
        with folder_lock(data_dir):
            save_settings(settings_file, replace(_current(settings_file), location=location))
            app = build_app(data_dir)
        return form.get("label", "").strip() or location.timezone

    @web.get("/", defaults={"day": None})
    @web.get("/day/<date:day>")
    @locked
    def day_page(day: date | None) -> Response | str:
        """One day's outfits: today's at `/`, any other day's at `/day/<date>`, and `/?date=`
        opens the day it names. Today and later days are curated when first opened and
        their pictures started; a past day shows what it has, and starts nothing."""
        if _due_step(settings_file, app) is not None:
            return redirect(url_for("setup"))
        today = app.clock.today()
        if day is None:
            if asked := request.args.get("date"):
                return redirect(_day_url(_date(asked), today))
            day = today
        try:
            app.curate_day(day)
        except NotEnoughOutfits:
            return render_template(
                "too_few_items.html", page="today", day=day, supply=app.day_supply(day)
            )
        except PastDay:
            return render_template("no_day.html", page="history", day=day)
        if day >= today:
            _start_renders(app, day)
        view = app.day_view(day)
        shown = _shown(view, request.args.get("outfit", ""))
        return render_template(
            "today.html",
            page="today" if day >= today else "history",
            view=view,
            shown=shown,
            past=day < today,
            tomorrow=today + timedelta(days=1),
        )

    @web.post("/day/<date:day>/wear/<int:number>")
    @locked
    def wear(day: date, number: int) -> Response:
        try:
            app.choose_outfit(day, number - 1)
        except DomainError as error:
            flash(_refusal(error))
        else:
            today = app.clock.today()
            done = "You wore" if day < today else "You are wearing"
            _undoable(
                f"{done} outfit {number} {when(day, today)}.",
                url_for("undo_choice", day=day, outfit=number),
            )
        return _day_at(app, day, number)

    @web.post("/day/<date:day>/undo/choice")
    @locked
    def undo_choice(day: date) -> Response:
        """Forgets what was worn on the day. Sent from the notice after a choice, it returns to
        the outfit that was chosen."""
        try:
            app.undo_choice(day)
        except DomainError as error:
            flash(_refusal(error))
        else:
            flash(f"Nothing is marked as worn {when(day, app.clock.today())}.")
        return _day_at(app, day, request.args.get("outfit", type=int))

    @web.post("/day/<date:day>/reroll")
    @locked
    def reroll(day: date) -> Response:
        try:
            rerolled = app.reroll_day(day)
        except NotEnoughOutfits:
            seen = (
                f"You have seen every outfit your wardrobe makes {for_day(day, app.clock.today())}."
            )
            flash(seen)
        except DomainError as error:
            flash(_refusal(error))
        else:
            _undoable(REROLLED[len(rerolled.current_round)], url_for("undo_reroll", day=day))
            _start_renders(app, day)
        return _day_at(app, day, None)

    @web.post("/day/<date:day>/undo/reroll")
    @locked
    def undo_reroll(day: date) -> Response:
        try:
            app.undo_reroll(day)
        except DomainError as error:
            flash(_refusal(error))
        else:
            flash("The outfits from before are back.")
            _start_renders(app, day)
        return _day_at(app, day, None)

    @web.get("/day/<date:day>/wore")
    @locked
    def wore(day: date) -> str:
        suggestion = app.suggestions.get(day)
        worn = suggestion.worn if suggestion else None
        return _wore_form(app, day, set(worn.item_ids) if worn else set())

    @web.post("/day/<date:day>/wore")
    @locked
    def record_wore(day: date) -> Response | tuple[str, int]:
        item_ids = [ItemId(value) for value in request.form.getlist("item") if value]
        try:
            app.curate_day(day)
            app.record_worn_outfit(day, item_ids)
        except DomainError as error:
            return _wore_form(app, day, set(item_ids), _refusal(error)), 400
        _undoable(
            f"Saved what you wore {when(day, app.clock.today())}.",
            url_for("undo_choice", day=day),
        )
        return _day_at(app, day, None)

    @web.get("/day/<date:day>/earlier")
    @locked
    def earlier(day: date) -> Response | str:
        try:
            view = app.day_view(day)
        except DayNotFound:
            return _day_at(app, day, None)
        page = "today" if day >= app.clock.today() else "history"
        return render_template("earlier.html", page=page, view=view)

    @web.get("/history")
    @locked
    def history() -> str:
        entries = app.history(app.clock.today())
        return render_template("history.html", page="history", entries=entries)

    @web.get("/wardrobe")
    @locked
    def wardrobe() -> str:
        chosen = _filter(request.args.get("type", ""))
        entries = app.wardrobe_view(app.clock.today())
        if chosen.retired:
            retired = sorted(app.wardrobe.retired_items(), key=item_order)
            shown = [WardrobeEntry(item, None) for item in retired]
        else:
            shown = [entry for entry in entries if chosen.keeps(entry)]
        return render_template(
            "wardrobe.html",
            page="wardrobe",
            filters=FILTERS,
            chosen=chosen,
            entries=shown,
            total=len(entries),
            washing=sum(entry.in_wash_until is not None for entry in entries),
        )

    @web.get("/wardrobe/new")
    def new_item() -> str:
        return _item_form(MultiDict())

    @web.get("/wardrobe/<item_id>/edit")
    @locked
    def edit_item(item_id: str) -> str:
        item = _item(app, item_id)
        return _item_form(_form_of(item.details), item=item, back=request.args.get("type", ""))

    @web.post("/wardrobe/<item_id>/edit")
    @locked
    def revise_item(item_id: str) -> Response | tuple[str, int]:
        """Saves the form over the item. A photo is optional here and, when one is chosen,
        goes through the same checks as a new item's."""
        item = _item(app, item_id)
        upload = request.files.get("photo")
        back = request.form.get("type", "")
        try:
            details = _details(request.form)
            photo = _photo(upload) if upload and upload.filename else None
            revised = app.revise_item(item.id, details, photo)
        except FormError as error:
            return _item_form(request.form, str(error), item, back), 400
        except DomainError as error:
            return _item_form(request.form, _refusal(error), item, back), 400
        flash(f"Saved {revised.details.name}.")
        return redirect(_back_to_wardrobe())

    @web.post("/wardrobe/add")
    @locked
    def add_item() -> Response | tuple[str, int]:
        try:
            details = _details(request.form)
            photo = _photo(request.files.get("photo"))
            added = app.add_item(details, photo)
        except FormError as error:
            return _item_form(request.form, str(error)), 400
        except DomainError as error:
            return _item_form(request.form, _refusal(error)), 400
        flash(f"Added {added.details.name}.")
        return redirect(url_for("wardrobe"))

    @web.post("/wardrobe/<item_id>/retire")
    @locked
    def retire(item_id: str) -> Response:
        try:
            retired = app.retire_item(_item_id(item_id))
        except DomainError as error:
            flash(_refusal(error))
        else:
            back = _filter(request.form.get("type", "")).value or None
            _undoable(
                f"Retired {retired.details.name}. Past days still show it.",
                url_for("restore", item_id=retired.id, type=back),
            )
        return redirect(_back_to_wardrobe())

    @web.post("/wardrobe/<item_id>/restore")
    @locked
    def restore(item_id: str) -> Response:
        try:
            restored = app.unretire_item(_item_id(item_id))
        except DomainError as error:
            flash(_refusal(error))
        else:
            flash(f"Restored {restored.details.name}. It can be suggested again.")
        return redirect(_back_to_wardrobe())

    @web.post("/wardrobe/<item_id>/wash")
    @locked
    def wash(item_id: str) -> Response:
        try:
            washed = app.wash_item(_item_id(item_id), app.clock.today())
        except DomainError as error:
            flash(_refusal(error))
        else:
            flash(f"Marked {washed.details.name} as washed.")
        return redirect(_back_to_wardrobe())

    @web.get("/settings")
    @locked
    def settings() -> str:
        return _settings_form(data_dir, values_of(_current(settings_file)))

    @web.post("/settings")
    def save() -> Response | tuple[str, int]:
        """Checks everything first, so a refused form changes nothing, then saves the settings
        and the secrets that were typed or removed, and rebuilds the app on them. A typed BFL
        key is tried with BFL first, outside the lock; it is saved whatever BFL answers."""
        nonlocal app
        changes: list[tuple[Secret, str | None]] = []
        try:
            saved = parse_settings(raw_of(request.form))
            for name, _label, _hint, secret in SECRETS:
                value = request.form.get(name, "").strip()
                if value:
                    if secret is CALENDAR_URL:
                        check_calendar_url(value)
                    changes.append((secret, value))
                elif f"{name}.remove" in request.form:
                    changes.append((secret, None))
        except InvalidSettings as error:
            return _settings_form(
                data_dir, request.form, _refusal(InvalidSettings(in_labels(str(error))))
            ), 400
        key = request.form.get("bfl_api_key", "").strip()
        key_check = _key_check(key, saved) if key else None
        with folder_lock(data_dir):
            save_settings(settings_file, saved)
            for secret, value in changes:
                store_secret(data_dir, secret, value)
            app = build_app(data_dir)
        flash("Saved your settings. Today's outfits keep the settings they were curated with.")
        if key_check:
            flash(key_check)
        return redirect(url_for("settings"))

    @web.get("/settings/place")
    def find_place() -> str:
        city = request.args.get("city", "").strip()
        places, error = _places(app, city)
        return render_template("place.html", page="settings", city=city, places=places, error=error)

    @web.post("/settings/place")
    def use_place() -> Response:
        try:
            name = save_place(request.form)
        except InvalidSettings as error:
            flash(_refusal(error))
            return redirect(url_for("find_place"))
        flash(f"Your place is now {name}. Today's outfits keep the weather they were curated with.")
        return redirect(url_for("settings"))

    @web.get("/setup")
    def setup() -> Response | str:
        """The step a new data folder still needs: its place until there are settings, then
        its first clothes. The search for a place runs outside the lock."""
        with folder_lock(data_dir):
            step = _due_step(settings_file, app)
        if step is None:
            return redirect(url_for("day_page"))
        if step is Step.CLOTHES:
            return _setup_page(step)
        city = request.args.get("city", "").strip()
        places, error = _places(app, city)
        return _setup_page(step, city=city, places=places, error=error)

    @web.post("/setup/place")
    def setup_place() -> Response:
        try:
            name = save_place(request.form)
        except InvalidSettings as error:
            flash(_refusal(error))
            return redirect(url_for("setup"))
        flash(f"Your place is now {name}.")
        return redirect(url_for("setup_pictures"))

    @web.post("/setup/skip")
    @locked
    def skip_place() -> Response:
        """Saves the default settings, which have no place, so the setup moves on."""
        if not settings_file.exists():
            save_settings(settings_file, Settings())
        return redirect(url_for("setup_pictures"))

    @web.get("/setup/pictures")
    @locked
    def setup_pictures() -> str:
        return _setup_page(Step.PICTURES, key=secret_state(data_dir, BFL_API_KEY))

    @web.post("/setup/pictures")
    def save_key() -> Response:
        """Saves the BFL key, after asking BFL about it outside the lock, as Settings does."""
        nonlocal app
        key = request.form.get("bfl_api_key", "").strip()
        if key:
            check = _key_check(key, _current(settings_file))
            with folder_lock(data_dir):
                store_secret(data_dir, BFL_API_KEY, key)
                app = build_app(data_dir)
            flash("Saved your BFL API key.")
            flash(check)
        return redirect(url_for("setup"))

    @web.get("/login")
    def login() -> Response | str:
        if not password or session.get("signed_in"):
            return redirect(_local(request.args.get("next", "")))
        return render_template("login.html", page="login", secret=PASSWORD)

    @web.post("/login")
    def sign_in() -> Response | tuple[str, int]:
        given = request.form.get("password", "").encode()
        if not hmac.compare_digest(given, password.encode()):
            error = "That is not the password."
            return render_template("login.html", page="login", secret=PASSWORD, error=error), 403
        session.clear()
        session["signed_in"] = True
        session.permanent = True
        return redirect(_local(request.args.get("next", "")))

    @web.post("/logout")
    def sign_out() -> Response:
        session.clear()
        return redirect(url_for("login"))

    @web.get("/day/<date:day>/images/status")
    @locked
    def image_states(day: date) -> dict[str, str]:
        """Each of the day's pictures as ready, rendering, failed or waiting, after storing
        those that are done. Its page asks while a picture is being drawn; nothing here
        waits."""
        app.collect_images()
        try:
            view = app.day_view(day)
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
        except PhotoUnavailable:
            abort(404)

    return web


def _loopback(host: str) -> bool:
    """Whether only this machine can reach the address."""
    if host == "localhost":
        return True
    try:
        return ipaddress.ip_address(host).is_loopback
    except ValueError:
        return False


def _ip_address(name: str) -> bool:
    try:
        ipaddress.ip_address(name)
    except ValueError:
        return False
    return True


def _local(target: str) -> str:
    return target if LOCAL_PATH.fullmatch(target) else url_for("day_page")


def _followed_link() -> bool:
    """Whether the request opens a page in a tab, as following a link does, and not a
    picture, script, form or frame that another page loads without the user seeing it."""
    headers = request.headers
    return (
        request.method == "GET"
        and headers.get("Sec-Fetch-Mode") == "navigate"
        and headers.get("Sec-Fetch-Dest") == "document"
    )


def _again() -> str | None:
    """Where to try a refused request again: the same page, or nowhere for a form sent."""
    return request.full_path.removesuffix("?") if request.method == "GET" else None


def _due_step(settings_file: Path, app: App) -> Step | None:
    """The setup step the data folder still needs, if any: a folder without settings needs
    its place, and a wardrobe without an item its first clothes."""
    if not settings_file.exists():
        return Step.PLACE
    if not app.wardrobe.active_items():
        return Step.CLOTHES
    return None


def _setup_page(step: Step, **context: object) -> str:
    steps = list(Step)
    return render_template(
        "setup.html",
        page="setup",
        Step=Step,
        steps=steps,
        step=step,
        done=steps[: steps.index(step)],
        **context,
    )


def _places(app: App, city: str) -> tuple[list[Place], str | None]:
    """The places called `city`, or why the search failed."""
    if not city:
        return [], None
    try:
        return app.places.find(city), None
    except SourceUnavailable as error:
        return [], f"The city search failed: {error}."


def _location(form: Mapping[str, str]) -> Location:
    try:
        latitude = float(form.get("latitude", ""))
        longitude = float(form.get("longitude", ""))
    except ValueError:
        raise InvalidSettings("the place has no coordinates") from None
    return Location(latitude, longitude, form.get("timezone", ""))


def _start_renders(app: App, day: date) -> None:
    """Starts the renders of the day's images that are missing. A render that does not start
    leaves its outfit with a placeholder; the page still shows."""
    if not app.renders_images:
        return
    try:
        app.render_day_images(day)
    except OSError as error:
        logger.warning("the images of %s were not started: %s", day, error)


def _key_check(key: str, settings: Settings) -> str:
    """What BFL says of the key, asked with a request that costs no credits."""
    try:
        balance = bfl_credits(key, settings.imaging)
    except ApiKeyRefused:
        return "BFL refused the API key, so no pictures can be drawn. Check that it is complete."
    except ImageGenerationFailed as error:
        return f"The API key could not be checked: {error}. Pictures will show whether it works."
    amount = f"{balance:,.2f}".removesuffix(".00")
    return f"BFL accepted the API key. The account has {amount} credits."


def _undoable(text: str, undo: str) -> None:
    """Shows `text` once on the next page with an Undo button that posts to `undo`. The
    address travels as the message's flash category, the one string Flask keeps beside it."""
    flash(text, undo)


def _notices() -> list[Notice]:
    return [
        Notice(text, None if category == PLAIN else category)
        for category, text in get_flashed_messages(with_categories=True)
    ]


def _day_url(day: date, today: date, outfit: int | None = None, anchor: str | None = None) -> str:
    """The page of `day`, showing `outfit`. Today's is `/`, so it keeps one address."""
    return url_for("day_page", day=None if day == today else day, outfit=outfit, _anchor=anchor)


def _day_at(app: App, day: date, number: int | None) -> Response:
    """The day's page, showing outfit `number` when one is given, so a phone stays on that
    outfit."""
    anchor = None if number is None else f"outfit-{number}"
    return redirect(_day_url(day, app.clock.today(), number, anchor))


def _date(text: str) -> date:
    """The day a query names, or not found."""
    try:
        return date.fromisoformat(text)
    except ValueError:
        abort(404)


def _refusal(error: DomainError) -> str:
    for kind, text in REFUSALS.items():
        if isinstance(error, kind):
            return text
    text = str(error)
    return text[:1].upper() + text[1:] + "."


def _wore_form(app: App, day: date, selected: set[ItemId], error: str | None = None) -> str:
    active = sorted(app.wardrobe.active_items(), key=item_order)
    fields = [
        (label, items, several)
        for category, label, several in WORN_FIELDS
        if (items := [item for item in active if item.category == category])
    ]
    page = "today" if day >= app.clock.today() else "history"
    return render_template(
        "wore.html", page=page, day=day, fields=fields, selected=selected, error=error
    )


def _current(settings_file: Path) -> Settings:
    return load_settings(settings_file) if settings_file.exists() else Settings()


def _settings_form(data_dir: Path, values: Mapping[str, str], error: str | None = None) -> str:
    """The settings page. A secret is never shown, only where it comes from."""
    return render_template(
        "settings.html",
        page="settings",
        sections=sections(values),
        secrets=[
            (name, label, hint, secret_state(data_dir, secret), secret.variable)
            for name, label, hint, secret in SECRETS
        ],
        error=error,
    )


def _filter(value: str) -> Filter:
    return next((each for each in FILTERS if each.value == value), FILTERS[0])


def _back_to_wardrobe() -> str:
    """The wardrobe as the form's page showed it, filter included. The Undo of a notice names
    the filter in its address instead of a field."""
    return url_for("wardrobe", type=_filter(request.values.get("type", "")).value or None)


def _item_id(text: str) -> ItemId:
    if not ITEM_ID.fullmatch(text):
        abort(404)
    return ItemId(text)


def _item(app: App, text: str) -> ClothingItem:
    """The item a page's address names, retired or not; any other address is not found."""
    try:
        [item] = app.wardrobe.get_many([_item_id(text)])
    except ItemNotFound:
        abort(404)
    return item


def _item_form(
    form: MultiDict[str, str],
    error: str | None = None,
    item: ClothingItem | None = None,
    back: str = "",
) -> str:
    """The form to add an item or, given `item`, to edit it. `back` is the wardrobe filter
    the page returns to."""
    return render_template(
        "item.html",
        page="wardrobe",
        form=form,
        error=error,
        item=item,
        back=_filter(back).value,
        categories=list(Category),
        warmths=range(MIN_WARMTH, MAX_WARMTH + 1),
        dress_codes=list(DressCode),
        accept=",".join(sorted(READABLE)),
    )


def _form_of(details: ItemDetails) -> MultiDict[str, str]:
    """The item form filled in with the item's details, as `_details` reads it back."""
    fields = [
        ("name", details.name),
        ("category", details.category.value),
        ("warmth", str(details.warmth)),
        *(("dress_code", code.name.lower()) for code in sorted(details.dress_codes)),
        ("colors", ", ".join(details.colors)),
        ("description", details.description),
        *([("waterproof", "on")] if details.waterproof else []),
    ]
    if details.wash is not None:
        fields += [("wash_wears", str(details.wash.wears)), ("wash_days", str(details.wash.days))]
    return MultiDict(fields)


def _details(form: MultiDict[str, str]) -> ItemDetails:
    try:
        category = Category(form.get("category", ""))
    except ValueError:
        raise FormError("Choose the kind of item.") from None
    try:
        warmth = int(form.get("warmth", ""))
    except ValueError:
        raise FormError(f"Warmth is a number from {MIN_WARMTH} to {MAX_WARMTH}.") from None
    codes = [code for code in DressCode if code.name.lower() in form.getlist("dress_code")]
    colors = (part.strip() for part in form.get("colors", "").split(","))
    return ItemDetails(
        name=form.get("name", "").strip(),
        category=category,
        warmth=warmth,
        dress_codes=frozenset(codes),
        colors=tuple(color for color in colors if color),
        description=form.get("description", "").strip(),
        waterproof="waterproof" in form,
        wash=_wash_cycle(form.get("wash_wears", ""), form.get("wash_days", "")),
    )


def _wash_cycle(wears: str, days: str) -> WashCycle | None:
    if not wears.strip() and not days.strip():
        return None
    try:
        return WashCycle(int(wears), int(days))
    except ValueError:
        raise FormError("Give both the wears before a wash and the days it takes.") from None


def _photo(upload: FileStorage | None) -> Image:
    if upload is None or not upload.filename:
        raise FormError("Choose a photo of the item.")
    try:
        return shrink(Image(upload.read(), upload.mimetype), STORED_MAX_PIXELS)
    except UnusablePhoto as error:
        raise FormError(f"The photo {error}.") from None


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
    return response
