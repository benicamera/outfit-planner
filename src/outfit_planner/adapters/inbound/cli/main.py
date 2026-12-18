"""The command line: one command per use case, each printing plain text."""

from __future__ import annotations

import argparse
import mimetypes
import os
import sys
from collections.abc import Callable, Sequence
from datetime import date
from pathlib import Path

from outfit_planner.adapters.inbound.cli.format import (
    SHORT_ID,
    format_day,
    format_item,
    format_weather,
    item_order,
)
from outfit_planner.adapters.outbound.persistence.json_files import CorruptStore
from outfit_planner.adapters.outbound.storage.files import folder_lock
from outfit_planner.application.ports import Image, SourceUnavailable, WardrobeRepository
from outfit_planner.bootstrap import App, build_app
from outfit_planner.domain.errors import DayNotFound, DomainError, ItemNotFound
from outfit_planner.domain.suggestion import OUTFITS_PER_ROUND, DailySuggestion
from outfit_planner.domain.wardrobe import (
    Category,
    DressCode,
    ItemDetails,
    ItemId,
    WashCycle,
)


class CliError(Exception):
    """An argument the parser accepted that names nothing usable."""


Command = Callable[[App, argparse.Namespace], str]
"""Takes the app and the parsed arguments and returns the text to print."""


def main(argv: Sequence[str] | None = None) -> int:
    args = _parser().parse_args(argv)
    try:
        with folder_lock(args.data_dir):
            print(args.run(build_app(args.data_dir), args))
    except DayNotFound as error:
        print(f"error: {error} has no outfits yet, run `today` first", file=sys.stderr)
        return 1
    except (CliError, DomainError, CorruptStore) as error:
        print(f"error: {error}", file=sys.stderr)
        return 1
    except OSError as error:
        print(f"error: {error.strerror}: {error.filename}", file=sys.stderr)
        return 1
    return 0


def _today(app: App, args: argparse.Namespace) -> str:
    return _show(app, app.curate_day(_day(app, args.date)))


def _reroll(app: App, args: argparse.Namespace) -> str:
    return _show(app, app.reroll_day(_day(app, args.date)))


def _choose(app: App, args: argparse.Namespace) -> str:
    return _show(app, app.choose_outfit(_day(app, args.date), args.number - 1))


def _wore(app: App, args: argparse.Namespace) -> str:
    item_ids = [_resolve(app.wardrobe, ref) for ref in args.items]
    return _show(app, app.record_worn_outfit(_day(app, args.date), item_ids))


def _weather(app: App, args: argparse.Namespace) -> str:
    try:
        return format_weather(app.weather.forecast(_day(app, args.date)))
    except SourceUnavailable as error:
        return f"weather unavailable: {error}"


def _items(app: App, args: argparse.Namespace) -> str:
    items = sorted(app.wardrobe.active_items(), key=item_order)
    return "\n".join(format_item(item) for item in items) or "no items"


def _add(app: App, args: argparse.Namespace) -> str:
    details = ItemDetails(
        name=args.name,
        category=Category(args.category),
        warmth=args.warmth,
        dress_codes=frozenset(DressCode[code.upper()] for code in args.dress_code),
        colors=tuple(args.color),
        description=args.description,
        waterproof=args.waterproof,
        wash=_wash_cycle(args.wash_wears, args.wash_days),
    )
    return app.add_item(details, _photo(args.photo)).id


def _retire(app: App, args: argparse.Namespace) -> str:
    return f"retired {app.retire_item(_resolve(app.wardrobe, args.item)).details.name}"


def _wash(app: App, args: argparse.Namespace) -> str:
    day = _day(app, args.date)
    washed = app.wash_item(_resolve(app.wardrobe, args.item), day)
    return f"washed {washed.details.name} on {day}"


# Arguments, parsed at the boundary.


def _me(app: App, args: argparse.Namespace) -> str:
    app.set_user_photo(_photo(args.photo))
    return "outfit images will show you wearing each outfit"


def _day(app: App, text: str | None) -> date:
    if text is None:
        return app.clock.today()
    try:
        return date.fromisoformat(text)
    except ValueError:
        raise CliError(f"{text!r} is not a date such as 2026-12-17") from None


def _resolve(wardrobe: WardrobeRepository, ref: str) -> ItemId:
    """A full item id, or a prefix of exactly one active item's id."""
    active = [item.id for item in wardrobe.active_items()]
    matches = [item_id for item_id in active if item_id == ref] or [
        item_id for item_id in active if item_id.startswith(ref)
    ]
    if len(matches) > 1:
        shown = ", ".join(item_id[:SHORT_ID] for item_id in matches)
        raise CliError(f"{ref!r} matches several items: {shown}")
    if matches:
        return matches[0]
    try:
        [item] = wardrobe.get_many([ItemId(ref)])
    except ItemNotFound:
        raise CliError(f"no item matches {ref!r}") from None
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
    media_type, _ = mimetypes.guess_type(path.name)
    if media_type is None or not media_type.startswith("image/"):
        raise CliError(f"{path} is not an image file")
    try:
        return Image(path.read_bytes(), media_type)
    except OSError as error:
        raise CliError(f"cannot read {path}: {error.strerror}") from error


def _wash_cycle(wears: int | None, days: int | None) -> WashCycle | None:
    if wears is None and days is None:
        return None
    if wears is None or days is None:
        raise CliError("--wash-wears and --wash-days go together")
    return WashCycle(wears, days)


def _show(app: App, day: DailySuggestion) -> str:
    outfits = [*day.current_round, *([day.worn] if day.worn else [])]
    item_ids = {item_id for outfit in outfits for item_id in outfit.item_ids}
    return format_day(day, {item.id: item for item in app.wardrobe.get_many(item_ids)})


def _parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        prog="outfit-planner", description="Three outfits a day from your own wardrobe."
    )
    home = os.environ.get("OUTFIT_PLANNER_HOME") or Path.home() / ".outfit-planner"
    parser.add_argument(
        "--data-dir",
        type=Path,
        default=Path(home),
        help="the folder of your data (default: $OUTFIT_PLANNER_HOME or ~/.outfit-planner)",
    )
    dated = argparse.ArgumentParser(add_help=False)
    dated.add_argument("--date", help="a day such as 2026-12-17 (default: today)")
    commands = parser.add_subparsers(required=True, metavar="COMMAND")

    def command(
        name: str, run: Command, about: str, *parents: argparse.ArgumentParser
    ) -> argparse.ArgumentParser:
        sub = commands.add_parser(name, help=about, description=about, parents=list(parents))
        sub.set_defaults(run=run)
        return sub

    command("today", _today, "show the day's three outfits, curating them once", dated)
    command("reroll", _reroll, "offer three new outfits for the day", dated)
    choose = command("choose", _choose, "pick one of the three outfits", dated)
    choose.add_argument("number", type=int, choices=range(1, OUTFITS_PER_ROUND + 1))
    wore = command("wore", _wore, "record an outfit that was not suggested", dated)
    wore.add_argument("items", nargs="+", metavar="ITEM", help="an item id or its prefix")
    command("weather", _weather, "show the day's forecast", dated)
    command("items", _items, "list the active items")
    add = command("add", _add, "add an item with its photo and print its id")
    add.add_argument("name", type=_text)
    add.add_argument("--category", required=True, choices=[each.value for each in Category])
    add.add_argument("--warmth", required=True, type=int, help="1 (very light) to 5 (very warm)")
    add.add_argument(
        "--dress-code",
        required=True,
        action="append",
        choices=[code.name.lower() for code in DressCode],
        help="repeat for each dress code the item suits",
    )
    add.add_argument("--photo", required=True, type=Path, help="an image file of the item")
    add.add_argument(
        "--color", action="append", type=_text, default=[], help="repeat for each colour"
    )
    add.add_argument("--description", type=_text, default="")
    add.add_argument("--waterproof", action="store_true")
    add.add_argument("--wash-wears", type=int, metavar="N", help="wears before it is washed")
    add.add_argument("--wash-days", type=int, metavar="D", help="days the wash takes")
    retire = command("retire", _retire, "retire an item; past days keep it")
    retire.add_argument("item", metavar="ITEM", help="an item id or its prefix")
    wash = command("wash", _wash, "wash an item by hand", dated)
    wash.add_argument("item", metavar="ITEM", help="an item id or its prefix")
    me = command("me", _me, "set a photo of you, which outfit images show wearing the outfit")
    me.add_argument("photo", type=Path, help="an image file of you, ideally full-body")
    return parser
