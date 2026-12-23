"""The command line: one command per use case, each printing plain text."""

from __future__ import annotations

import argparse
import dataclasses
import mimetypes
import os
import re
import sys
from collections.abc import Callable, Sequence
from datetime import date
from pathlib import Path
from typing import Any

from outfit_planner.adapters.inbound.cli.format import (
    SHORT_ID,
    dress_code_name,
    format_day,
    format_items,
    format_supply,
    format_weather,
)
from outfit_planner.adapters.inbound.cli.schedule import schedule_entries
from outfit_planner.adapters.outbound.imaging.shrink import (
    STORED_MAX_PIXELS,
    UnusablePhoto,
    shrink,
)
from outfit_planner.adapters.outbound.persistence.json_files import CorruptStore
from outfit_planner.adapters.outbound.storage.files import FolderBusy, folder_lock
from outfit_planner.application.ports import (
    Image,
    RenderFailed,
    Rendering,
    SourceUnavailable,
    WardrobeRepository,
)
from outfit_planner.application.render_day_images import tried_again
from outfit_planner.application.wardrobe import item_order
from outfit_planner.bootstrap import App, build_app
from outfit_planner.domain.errors import DayNotFound, DomainError, ItemNotFound, NotEnoughOutfits
from outfit_planner.domain.suggestion import OUTFITS_PER_ROUND, DailySuggestion
from outfit_planner.domain.wardrobe import (
    Category,
    DressCode,
    ItemDetails,
    ItemId,
    WashCycle,
)

CATEGORIES = [each.value for each in Category]
DRESS_CODES = [dress_code_name(code) for code in DressCode]
DRESS_CODE_METAVAR = ("{" + ",".join(DRESS_CODES) + "}", "CODE")
"""Shows the choices as `--category` does, then that more may follow."""
ITEM_HELP = "the item's name, its id or a prefix of its id"


class CliError(Exception):
    """An argument the parser accepted that names nothing usable."""


Command = Callable[[App, argparse.Namespace], str]
"""Takes the app and the parsed arguments and returns the text to print."""


def main(argv: Sequence[str] | None = None) -> int:
    args = _parser().parse_args(argv)
    try:
        if args.serve:
            _serve(args)
            return 0
        with folder_lock(args.data_dir):
            text = args.run(build_app(args.data_dir), args)
        if text:
            print(text)
    except DayNotFound as error:
        print(f"error: {error} has no outfits yet, run `today` first", file=sys.stderr)
        return 1
    except (CliError, DomainError, CorruptStore, FolderBusy) as error:
        print(f"error: {error}", file=sys.stderr)
        return 1
    except OSError as error:
        print(f"error: {error.strerror}: {error.filename}", file=sys.stderr)
        return 1
    return 0


def _today(app: App, args: argparse.Namespace) -> str:
    return _show(app, _curate(app, _day(app, args.date)))


def _reroll(app: App, args: argparse.Namespace) -> str:
    return _show(app, app.reroll_day(_day(app, args.date)))


def _choose(app: App, args: argparse.Namespace) -> str:
    return _show(app, app.choose_outfit(_day(app, args.date), args.number - 1))


def _undo(app: App, args: argparse.Namespace) -> str:
    undo = app.undo_choice if args.what == "choice" else app.undo_reroll
    return _show(app, undo(_day(app, args.date)))


def _wore(app: App, args: argparse.Namespace) -> str:
    item_ids = [_resolve(app.wardrobe, ref) for ref in args.items]
    return _show(app, app.record_worn_outfit(_day(app, args.date), item_ids))


def _weather(app: App, args: argparse.Namespace) -> str:
    try:
        return format_weather(app.weather.forecast(_day(app, args.date)))
    except SourceUnavailable as error:
        return f"weather unavailable: {error}"


def _items(app: App, args: argparse.Namespace) -> str:
    items = app.wardrobe.retired_items() if args.retired else app.wardrobe.active_items()
    listed = format_items(sorted(items, key=item_order))
    return listed or ("no retired items" if args.retired else "no items")


def _add(app: App, args: argparse.Namespace) -> str:
    details = ItemDetails(
        name=args.name,
        category=Category(args.category),
        warmth=args.warmth,
        dress_codes=frozenset(args.dress_code),
        colors=tuple(args.color),
        description=args.description,
        waterproof=args.waterproof,
        wash=_wash_cycle(args.wash_wears, args.wash_days),
    )
    added = app.add_item(details, _photo(args.photo))
    return f"added {added.details.name} (id {added.id[:SHORT_ID]})"


def _edit(app: App, args: argparse.Namespace) -> str:
    """Changes only what the options name; the photo goes through the same checks as `add`."""
    [item] = app.wardrobe.get_many([_resolve(app.wardrobe, args.item)])
    changes = {
        "name": args.name,
        "category": None if args.category is None else Category(args.category),
        "warmth": args.warmth,
        "dress_codes": None if args.dress_code is None else frozenset(args.dress_code),
        "colors": () if args.no_colors else None if args.color is None else tuple(args.color),
        "description": args.description,
        "waterproof": args.waterproof,
    }
    details = dataclasses.replace(
        item.details,
        **{field: value for field, value in changes.items() if value is not None},
        wash=_edited_wash(item.details.wash, args),
    )
    photo = None if args.photo is None else _photo(args.photo)
    revised = app.revise_item(item.id, details, photo)
    if revised == item:
        return f"{item.details.name} is unchanged"
    return f"edited {revised.details.name}"


def _retire(app: App, args: argparse.Namespace) -> str:
    retired = app.retire_item(_resolve(app.wardrobe, args.item))
    return f"retired {retired.details.name}; `unretire` brings it back"


def _unretire(app: App, args: argparse.Namespace) -> str:
    restored = app.unretire_item(_resolve(app.wardrobe, args.item, retired=True))
    return f"restored {restored.details.name}"


def _wash(app: App, args: argparse.Namespace) -> str:
    day = _day(app, args.date)
    washed = app.wash_item(_resolve(app.wardrobe, args.item), day)
    return f"washed {washed.details.name} on {day}"


# Arguments, parsed at the boundary.


def _render(app: App, args: argparse.Namespace) -> str:
    day = _curate(app, _day(app, args.date)).day
    result = app.render_day_images(day)
    if result.failures and not result.started:
        raise CliError(f"no image render started: {result.failures[0].detail}")
    lines = [f"started {result.started} image render(s) for {day}; `collect` stores them"]
    lines += [f"not started: {failure.detail}" for failure in result.failures]
    return "\n".join(lines)


def _collect(app: App, args: argparse.Namespace) -> str:
    """Says nothing when nothing changed, so a scheduler that mails output stays quiet."""
    done = app.collect_images()
    if not (done.stored or done.failed):
        return ""
    return f"{done.stored} image(s) stored, {done.failed} failed, {done.pending} still rendering"


def _images(app: App, args: argparse.Namespace) -> str:
    planned = app.plan_day_renders(_day(app, args.date))
    renders = app.renders.all()
    lines: list[str] = []
    for number, render in enumerate(planned.outfits, start=1):
        names = ", ".join(item.details.name for item in sorted(render.items, key=item_order))
        path = app.images.path(render.key)
        state = renders.get(render.key)
        if path is not None:
            shown = str(path)
        elif isinstance(state, Rendering):
            shown = "pending, rendering"
        elif isinstance(state, RenderFailed):
            again = "`render` tries again" if tried_again(state) else "not tried again"
            shown = f"failed: {state.detail}; {again}"
        else:
            shown = "pending, not started: run `render`"
        lines.append(f"{number}. {names}: {shown}")
    return "\n".join(lines)


def _schedule(app: App, args: argparse.Namespace) -> str:
    return schedule_entries(args.data_dir, args.at, args.every, sys.platform)


def _serve(args: argparse.Namespace) -> None:
    """Runs the web UI until interrupted. It locks the data folder per request, not for its
    lifetime, and Flask is imported only here, so the scheduled commands start quickly."""
    from outfit_planner.adapters.inbound.web.app import serve

    serve(args.data_dir, args.host, args.port, args.allow_host)


def _me(app: App, args: argparse.Namespace) -> str:
    app.set_user_photo(_photo(args.photo))
    return "outfit images will show you wearing each outfit"


def _clock_time(text: str) -> str:
    try:
        hour, minute = (int(part) for part in text.split(":"))
    except ValueError:
        raise argparse.ArgumentTypeError(f"{text!r} is not a time such as 06:30") from None
    if not (0 <= hour < 24 and 0 <= minute < 60):
        raise argparse.ArgumentTypeError(f"{text!r} is not a time such as 06:30")
    return f"{hour:02d}:{minute:02d}"


def _day(app: App, text: str | None) -> date:
    if text is None:
        return app.clock.today()
    try:
        return date.fromisoformat(text)
    except ValueError:
        raise CliError(f"{text!r} is not a date such as 2026-12-17") from None


def _resolve(wardrobe: WardrobeRepository, ref: str, retired: bool = False) -> ItemId:
    """The item with `ref` as its full id or, among the active items (the retired ones with
    `retired`), the one with `ref` as its name in any case, else as a prefix of its id."""
    items = wardrobe.retired_items() if retired else wardrobe.active_items()
    name = ref.strip().casefold()
    for matches in (
        [item for item in items if item.id == ref],
        [item for item in items if item.details.name.strip().casefold() == name],
        [item for item in items if item.id.startswith(ref)],
    ):
        if len(matches) > 1:
            shown = ", ".join(f"{item.id[:SHORT_ID]} {item.details.name}" for item in matches)
            raise CliError(f"{ref!r} matches several items: {shown}")
        if matches:
            return matches[0].id
    try:
        [item] = wardrobe.get_many([ItemId(ref)])
    except ItemNotFound:
        raise CliError(f"no {'retired ' if retired else ''}item matches {ref!r}") from None
    return item.id


def _text(value: str) -> str:
    """An argument that is valid text. A terminal in another encoding can pass bytes that
    are not, which would only fail later, when the item is written."""
    try:
        value.encode("utf-8")
    except UnicodeEncodeError:
        raise argparse.ArgumentTypeError(f"{value!r} is not valid UTF-8 text") from None
    return value


def _photo(path: Path) -> Image:
    """The photo in the file, decoded to prove it is one and shrunk to be stored."""
    media_type, _ = mimetypes.guess_type(path.name)
    try:
        data = path.read_bytes()
    except OSError as error:
        raise CliError(f"cannot read {path}: {error.strerror}") from error
    try:
        return shrink(Image(data, media_type or "application/octet-stream"), STORED_MAX_PIXELS)
    except UnusablePhoto as error:
        raise CliError(f"{path} {error}") from None


def _dress_code(text: str) -> DressCode:
    """A dress code in any case, its words joined by a hyphen, an underscore or a space."""
    code = DressCode.__members__.get(re.sub(r"[\s_-]+", "_", text.strip()).upper())
    if code is None:
        choices = ", ".join(repr(name) for name in DRESS_CODES)
        raise argparse.ArgumentTypeError(f"invalid choice: {text!r} (choose from {choices})")
    return code


def _wash_cycle(wears: int | None, days: int | None) -> WashCycle | None:
    if wears is None and days is None:
        return None
    if wears is None or days is None:
        raise CliError("--wash-wears and --wash-days go together")
    return WashCycle(wears, days)


def _edited_wash(current: WashCycle | None, args: argparse.Namespace) -> WashCycle | None:
    """The wash cycle after `edit`: gone with --no-wash, else the current one with what the
    options change. An item without one needs both options to get one."""
    if args.no_wash:
        if args.wash_wears is not None or args.wash_days is not None:
            raise CliError("--no-wash cannot go with --wash-wears or --wash-days")
        return None
    if current is None:
        return _wash_cycle(args.wash_wears, args.wash_days)
    wears = current.wears if args.wash_wears is None else args.wash_wears
    return WashCycle(wears, current.days if args.wash_days is None else args.wash_days)


def _curate(app: App, day: date) -> DailySuggestion:
    """The day, curated once. A wardrobe that makes no outfit is told what to add."""
    try:
        return app.curate_day(day)
    except NotEnoughOutfits:
        raise CliError(format_supply(app.day_supply(day))) from None


def _show(app: App, day: DailySuggestion) -> str:
    """The day's outfits, and below them why there are fewer than three, if there are."""
    outfits = [*day.current_round, *([day.worn] if day.worn else [])]
    item_ids = {item_id for outfit in outfits for item_id in outfit.item_ids}
    text = format_day(day, {item.id: item for item in app.wardrobe.get_many(item_ids)})
    if len(day.current_round) < OUTFITS_PER_ROUND and (
        note := format_supply(app.day_supply(day.day))
    ):
        text += f"\n{note}"
    return text


class _ShowVersion(argparse.Action):
    """Prints the installed version and exits. It looks the version up only when asked, so
    the scheduled commands do not pay for reading the package metadata."""

    def __call__(
        self,
        parser: argparse.ArgumentParser,
        namespace: argparse.Namespace,
        values: str | Sequence[Any] | None,
        option_string: str | None = None,
    ) -> None:
        from importlib.metadata import version

        print(f"{parser.prog} {version('outfit-planner')}")
        parser.exit()


def _parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        prog="outfit-planner", description="Three outfits a day from your own wardrobe."
    )
    parser.add_argument(
        "--version",
        action=_ShowVersion,
        nargs=0,
        default=argparse.SUPPRESS,
        help="show the version and exit",
    )
    home = os.environ.get("OUTFIT_PLANNER_HOME") or Path.home() / ".outfit-planner"
    parser.add_argument(
        "--data-dir",
        type=Path,
        default=Path(home),
        help="the folder of your data (default: $OUTFIT_PLANNER_HOME or ~/.outfit-planner)",
    )
    parser.set_defaults(serve=False)
    dated = argparse.ArgumentParser(add_help=False)
    dated.add_argument("--date", help="a day such as 2026-12-17 (default: today)")
    commands = parser.add_subparsers(required=True, metavar="COMMAND")

    def command(
        name: str, run: Command, about: str, *parents: argparse.ArgumentParser
    ) -> argparse.ArgumentParser:
        sub = commands.add_parser(name, help=about, description=about, parents=list(parents))
        sub.set_defaults(run=run)
        return sub

    command("today", _today, "show the day's outfits, curating them once", dated)
    command("reroll", _reroll, "offer new outfits for the day", dated)
    choose = command("choose", _choose, "pick one of the day's outfits", dated)
    choose.add_argument("number", type=int, choices=range(1, OUTFITS_PER_ROUND + 1))
    undo = command("undo", _undo, "undo the day's choice or its last re-roll", dated)
    undo.add_argument(
        "what",
        choices=["choice", "reroll"],
        help="choice: forget what was worn, chosen or recorded with `wore`; "
        "reroll: bring back the outfits shown before the last re-roll",
    )
    wore = command("wore", _wore, "record an outfit that was not suggested", dated)
    wore.add_argument("items", nargs="+", metavar="ITEM", help=ITEM_HELP)
    command("weather", _weather, "show the day's forecast", dated)
    items = command("items", _items, "list the active items")
    items.add_argument("--retired", action="store_true", help="list the retired items instead")
    add = command("add", _add, "add an item with its photo")
    add.add_argument("name", type=_text)
    add.add_argument("--category", required=True, choices=CATEGORIES)
    add.add_argument("--warmth", required=True, type=int, help="1 (very light) to 5 (very warm)")
    add.add_argument(
        "--dress-code",
        required=True,
        nargs="+",
        action="extend",
        type=_dress_code,
        metavar=DRESS_CODE_METAVAR,
        help="each dress code the item suits",
    )
    add.add_argument("--photo", required=True, type=Path, help="an image file of the item")
    add.add_argument(
        "--color", nargs="+", action="extend", type=_text, default=[], help="each of its colours"
    )
    add.add_argument("--description", type=_text, default="")
    add.add_argument("--waterproof", action="store_true")
    add.add_argument("--wash-wears", type=int, metavar="N", help="wears before it is washed")
    add.add_argument("--wash-days", type=int, metavar="D", help="days the wash takes")
    edit = command("edit", _edit, "change an item; what no option names stays as it is")
    edit.add_argument("item", metavar="ITEM", help=ITEM_HELP)
    edit.add_argument("--name", type=_text)
    edit.add_argument("--category", choices=CATEGORIES)
    edit.add_argument("--warmth", type=int, help="1 (very light) to 5 (very warm)")
    edit.add_argument(
        "--dress-code",
        nargs="+",
        action="extend",
        type=_dress_code,
        metavar=DRESS_CODE_METAVAR,
        help="each dress code the item suits, replacing them all",
    )
    edit.add_argument("--photo", type=Path, help="a new image file of the item")
    colors = edit.add_mutually_exclusive_group()
    colors.add_argument(
        "--color", nargs="+", action="extend", type=_text, help="each colour, replacing them all"
    )
    colors.add_argument("--no-colors", action="store_true", help="remove every colour")
    edit.add_argument("--description", type=_text)
    edit.add_argument("--waterproof", action=argparse.BooleanOptionalAction)
    edit.add_argument("--wash-wears", type=int, metavar="N", help="wears before it is washed")
    edit.add_argument("--wash-days", type=int, metavar="D", help="days the wash takes")
    edit.add_argument("--no-wash", action="store_true", help="the item never goes to the wash")
    retire = command("retire", _retire, "retire an item; past days keep it")
    retire.add_argument("item", metavar="ITEM", help=ITEM_HELP)
    unretire = command("unretire", _unretire, "bring a retired item back into the wardrobe")
    unretire.add_argument("item", metavar="ITEM", help="the retired item's name, id or id prefix")
    wash = command("wash", _wash, "wash an item by hand", dated)
    wash.add_argument("item", metavar="ITEM", help=ITEM_HELP)
    command(
        "render", _render, "start rendering the day's outfit images, curating it if needed", dated
    )
    command("collect", _collect, "store the outfit images that are ready; quiet if none")
    command("images", _images, "show each outfit's image file, or that it is pending", dated)
    schedule = command("schedule", _schedule, "print the OS scheduler entries for the daily job")
    schedule.add_argument(
        "--at", type=_clock_time, default="06:30", help="when to curate and render (HH:MM)"
    )
    schedule.add_argument(
        "--every",
        type=int,
        default=1,
        choices=range(1, 60),
        metavar="MINUTES",
        help="how often to collect finished images (default: every minute)",
    )
    me = command("me", _me, "set a photo of you, which outfit images show wearing the outfit")
    me.add_argument(
        "photo",
        type=Path,
        help="an image file of you, ideally full-body in plain, close-fitting clothes",
    )
    about = "serve the web UI on this machine until stopped with Ctrl+C"
    serve = commands.add_parser("serve", help=about, description=about)
    serve.set_defaults(serve=True)
    serve.add_argument(
        "--host",
        default="127.0.0.1",
        help="the address to listen on (default: 127.0.0.1, this machine only); "
        "any other needs a password in $OUTFIT_PLANNER_PASSWORD or the file `password`",
    )
    serve.add_argument("--port", type=int, default=8000, help="the port (default: 8000)")
    serve.add_argument(
        "--allow-host",
        action="append",
        default=[],
        metavar="NAME",
        help="also answer requests for this host name, such as pi.local; repeat for each "
        "(IP addresses and localhost are always answered)",
    )
    return parser
