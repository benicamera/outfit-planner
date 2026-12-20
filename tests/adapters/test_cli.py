import json
import re
from collections.abc import Callable, Iterator
from dataclasses import dataclass, replace
from datetime import date, timedelta
from importlib.metadata import version
from pathlib import Path

import cv2
import numpy as np
import pytest

from outfit_planner.adapters.inbound.cli.main import main
from outfit_planner.adapters.outbound.clock import SystemClock
from outfit_planner.adapters.outbound.imaging.shrink import STORED_MAX_PIXELS
from outfit_planner.adapters.outbound.storage import files
from outfit_planner.adapters.outbound.storage.files import folder_lock
from outfit_planner.bootstrap import build_app
from outfit_planner.domain.wardrobe import ClothingItem, DressCode, ItemId, WashCycle
from tests.adapters.fake_bfl import API_KEY, FakeBfl, running
from tests.adapters.fake_feed import FakeFeed, calendar
from tests.adapters.fake_feed import running as serving_feed
from tests.builders import oversized_png

DAY = "2026-12-17"
SHORT = 8
WARDROBE = [
    ("tee", "top", "1"),
    ("sweater", "top", "4"),
    ("shorts", "bottom", "1"),
    ("jeans", "bottom", "3"),
    ("dress", "one-piece", "2"),
    ("sneakers", "shoes", "2"),
    ("boots", "shoes", "4", "--waterproof"),
    ("coat", "outerwear", "4", "--waterproof"),
]
"""Two tops, two bottoms, a dress, two shoes, a coat, as in `tests.builders.wardrobe`."""


def _png(shade: int) -> bytes:
    """A small real PNG, since a photo is decoded when it is added."""
    return _encoded(".png", np.full((8, 8, 3), shade * 16, dtype=np.uint8))


def _encoded(kind: str, pixels: np.ndarray) -> bytes:
    ok, data = cv2.imencode(kind, pixels)
    assert ok
    return data.tobytes()


@dataclass(frozen=True)
class Result:
    code: int
    out: str
    err: str

    @property
    def outfits(self) -> list[str]:
        """The numbered outfit lines, without their numbers."""
        return re.findall(r"^\d\. (.*)$", self.out, re.MULTILINE)


Cli = Callable[..., Result]


@dataclass
class Today:
    """The date the command line takes as today. A test moves it on to make a day past."""

    day: date


@pytest.fixture
def today(monkeypatch: pytest.MonkeyPatch) -> Today:
    pinned = Today(date.fromisoformat(DAY))

    def today(_clock: SystemClock) -> date:
        return pinned.day

    monkeypatch.setattr(SystemClock, "today", today)
    return pinned


@pytest.fixture
def cli(tmp_path: Path, capsys: pytest.CaptureFixture[str], today: Today) -> Cli:
    def run(*argv: str) -> Result:
        code = main(["--data-dir", str(tmp_path / "data"), *argv])
        out, err = capsys.readouterr()
        return Result(code, out, err)

    return run


@pytest.fixture
def ids(cli: Cli, tmp_path: Path) -> dict[str, str]:
    """Adds the wardrobe and returns each item's id by name."""
    for number, (name, category, warmth, *flags) in enumerate(WARDROBE):
        photo = tmp_path / f"{name}.png"
        photo.write_bytes(_png(number))
        result = cli(
            "add", name, "--category", category, "--warmth", warmth, "--dress-code", "casual",
            "--photo", str(photo), *flags,
        )  # fmt: skip
        assert (result.code, result.err) == (0, "")
    return _ids(tmp_path)


def _ids(tmp_path: Path) -> dict[str, str]:
    """Each active item's id by its name."""
    items = build_app(tmp_path / "data").wardrobe.active_items()
    return {item.details.name: item.id for item in items}


def test_today_offers_three_outfits_from_the_wardrobe(cli: Cli, ids: dict[str, str]) -> None:
    result = cli("today", "--date", DAY)

    assert result.code == 0
    assert result.out.splitlines()[:3] == [DAY, "weather: unavailable", "appointments: unavailable"]
    assert len(set(result.outfits)) == 3
    for outfit in result.outfits:
        assert set(outfit.split(", ")) <= ids.keys()


def test_today_again_shows_the_same_day(cli: Cli, ids: dict[str, str]) -> None:
    first = cli("today", "--date", DAY)

    again = cli("today", "--date", DAY)

    assert again == first


def test_today_shows_a_past_day_as_it_was_and_can_still_correct_its_choice(
    cli: Cli, ids: dict[str, str], today: Today
) -> None:
    offered = cli("today", "--date", DAY)
    cli("choose", "1", "--date", DAY)
    today.day += timedelta(days=1)

    shown = cli("today", "--date", DAY)
    corrected = cli("choose", "3", "--date", DAY)

    assert shown.code == 0
    assert shown.outfits == [f"{offered.outfits[0]} (chosen)", *offered.outfits[1:]]
    assert corrected.outfits == [*offered.outfits[:2], f"{offered.outfits[2]} (chosen)"]


def test_a_past_day_without_outfits_gets_none(
    cli: Cli, ids: dict[str, str], tmp_path: Path
) -> None:
    past = (date.fromisoformat(DAY) - timedelta(days=1)).isoformat()

    today = cli("today", "--date", past)
    render = cli("render", "--date", past)

    assert (today.code, today.out) == (1, "")
    assert today.err == f"error: {past} is in the past, so it gets no new outfits\n"
    assert render.err == today.err
    assert not (tmp_path / "data" / "days" / f"{past}.json").exists()


def test_a_past_day_gets_no_new_outfits(cli: Cli, ids: dict[str, str], today: Today) -> None:
    offered = cli("today", "--date", DAY).outfits
    today.day += timedelta(days=1)

    result = cli("reroll", "--date", DAY)

    assert result.code == 1
    assert result.err == f"error: {DAY} is in the past, so it gets no new outfits\n"
    assert cli("today", "--date", DAY).outfits == offered


def test_choosing_marks_the_chosen_outfit(cli: Cli, ids: dict[str, str]) -> None:
    offered = cli("today", "--date", DAY).outfits

    result = cli("choose", "2", "--date", DAY)

    assert result.code == 0
    assert result.outfits == [offered[0], f"{offered[1]} (chosen)", offered[2]]


def test_a_reroll_offers_three_new_outfits(cli: Cli, ids: dict[str, str]) -> None:
    offered = cli("today", "--date", DAY).outfits

    result = cli("reroll", "--date", DAY)

    assert result.code == 0
    assert len(result.outfits) == 3
    assert not set(result.outfits) & set(offered)


def test_no_reroll_once_an_outfit_is_chosen(cli: Cli, ids: dict[str, str]) -> None:
    cli("today", "--date", DAY)
    cli("choose", "1", "--date", DAY)

    result = cli("reroll", "--date", DAY)

    assert result.code == 1
    assert result.err.startswith("error: ")


def test_undoing_the_choice_unsettles_the_day(cli: Cli, ids: dict[str, str]) -> None:
    offered = cli("today", "--date", DAY).outfits
    cli("choose", "2", "--date", DAY)

    result = cli("undo", "choice", "--date", DAY)

    assert (result.code, result.outfits) == (0, offered)
    assert cli("reroll", "--date", DAY).code == 0


def test_undoing_a_reroll_shows_the_outfits_before_and_never_offers_its_own_again(
    cli: Cli, ids: dict[str, str]
) -> None:
    offered = cli("today", "--date", DAY).outfits
    rerolled = cli("reroll", "--date", DAY).outfits

    result = cli("undo", "reroll", "--date", DAY)
    again = cli("reroll", "--date", DAY).outfits

    assert (result.code, result.outfits) == (0, offered)
    assert len(again) == 3
    assert not set(again) & {*offered, *rerolled}


def test_with_nothing_to_undo_undo_is_an_error(cli: Cli, ids: dict[str, str]) -> None:
    cli("today", "--date", DAY)

    choice = cli("undo", "choice", "--date", DAY)
    reroll = cli("undo", "reroll", "--date", DAY)

    assert (choice.code, choice.err) == (1, f"error: nothing is worn on {DAY}\n")
    assert (reroll.code, reroll.err) == (1, f"error: {DAY} has no re-roll to undo\n")


def test_another_worn_outfit_is_shown_by_its_item_prefixes(
    cli: Cli, ids: dict[str, str], tmp_path: Path
) -> None:
    photo = tmp_path / "scarf.png"
    photo.write_bytes(_png(9))
    cli(
        "add", "scarf", "--category", "accessory", "--warmth", "3", "--dress-code", "casual",
        "--photo", str(photo),
    )  # fmt: skip
    scarf = _ids(tmp_path)["scarf"]
    cli("today", "--date", DAY)

    # The curator suggests no accessories, so with the scarf this outfit is never offered.
    result = cli("wore", ids["boots"][:5], ids["dress"], ids["coat"][:8], scarf[:6], "--date", DAY)

    assert result.code == 0
    assert "worn: dress, coat, boots, scarf" in result.out.splitlines()


def test_an_item_prefix_that_matches_nothing_is_an_error(cli: Cli, ids: dict[str, str]) -> None:
    cli("today", "--date", DAY)

    result = cli("wore", "zzzz", ids["dress"], ids["boots"], "--date", DAY)

    assert (result.code, result.out) == (1, "")
    assert result.err.startswith("error: ")


def test_an_item_prefix_that_matches_several_items_is_an_error(
    cli: Cli, ids: dict[str, str]
) -> None:
    result = cli("retire", "")

    assert result.code == 1
    assert result.err.startswith("error: ")
    assert len(cli("items").out.splitlines()) == len(WARDROBE)


def test_a_retired_item_leaves_the_list(cli: Cli, ids: dict[str, str]) -> None:
    result = cli("retire", ids["tee"][:SHORT])

    assert (result.code, result.out) == (0, "retired tee; `unretire` brings it back\n")
    listed = cli("items").out.splitlines()
    assert len(listed) == len(WARDROBE) - 1
    assert f"{ids['jeans'][:SHORT]}  bottom     jeans     warmth 3  casual" in listed
    assert not any(" tee " in line for line in listed)


def test_items_lines_up_its_columns(cli: Cli, ids: dict[str, str]) -> None:
    listed = cli("items").out.splitlines()

    assert len({line.index(" warmth ") for line in listed}) == 1
    assert f"{ids['tee'][:SHORT]}  top        tee       warmth 1  casual" in listed


def test_add_names_the_item_and_the_id_that_items_lists(cli: Cli, tmp_path: Path) -> None:
    photo = tmp_path / "jeans.png"
    photo.write_bytes(_png(3))

    result = cli(
        "add", "blue jeans", "--category", "bottom", "--warmth", "3", "--dress-code", "casual",
        "--photo", str(photo),
    )  # fmt: skip

    short = _ids(tmp_path)["blue jeans"][:SHORT]
    assert (result.code, result.out) == (0, f"added blue jeans (id {short})\n")
    assert cli("items").out.startswith(f"{short}  bottom     blue jeans")


@pytest.mark.parametrize(
    "lists",
    [
        ["--dress-code", "casual", "smart-casual", "--color", "navy", "grey"],
        ["--dress-code", "casual", "--dress-code", "SMART_CASUAL", "--color", "navy",
         "--color", "grey"],
    ],
)  # fmt: skip
def test_an_option_that_takes_a_list_takes_several_values_or_repeats(
    cli: Cli, tmp_path: Path, lists: list[str]
) -> None:
    photo = tmp_path / "blazer.png"
    photo.write_bytes(_png(5))

    result = cli("add", "blazer", "--category", "outerwear", "--warmth", "3", *lists,
                 "--photo", str(photo))  # fmt: skip

    assert result.code == 0
    details = _stored(tmp_path, _ids(tmp_path)["blazer"]).details
    assert details.dress_codes == {DressCode.CASUAL, DressCode.SMART_CASUAL}
    assert details.colors == ("navy", "grey")
    assert cli("items").out.endswith("  casual, smart-casual\n")


def test_an_unknown_dress_code_is_a_usage_error_that_lists_them(
    cli: Cli, tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    with pytest.raises(SystemExit) as exit_:
        cli("add", "tie", "--category", "accessory", "--warmth", "1", "--dress-code",
            "smart-casul", "--photo", str(tmp_path / "tie.png"))  # fmt: skip

    assert exit_.value.code == 2
    assert (
        "argument --dress-code: invalid choice: 'smart-casul' "
        "(choose from 'sport', 'casual', 'smart-casual', 'business', 'formal')"
    ) in capsys.readouterr().err
    assert not (tmp_path / "data" / "wardrobe.json").exists()


def test_version_prints_the_installed_version(cli: Cli, capsys: pytest.CaptureFixture[str]) -> None:
    with pytest.raises(SystemExit) as exit_:
        cli("--version")

    assert exit_.value.code == 0
    assert capsys.readouterr().out == f"outfit-planner {version('outfit-planner')}\n"


def _stored(tmp_path: Path, item_id: str) -> ClothingItem:
    [item] = build_app(tmp_path / "data").wardrobe.get_many([ItemId(item_id)])
    return item


def test_edit_changes_only_what_its_options_name(
    cli: Cli, ids: dict[str, str], tmp_path: Path
) -> None:
    before = _stored(tmp_path, ids["tee"])

    result = cli(
        "edit", "tee", "--name", "White tee", "--warmth", "2", "--dress-code", "smart_casual",
        "--dress-code", "casual", "--color", "white", "--waterproof",
    )  # fmt: skip

    assert (result.code, result.out) == (0, "edited White tee\n")
    after = _stored(tmp_path, ids["tee"])
    assert after.photo == before.photo
    assert after.details == replace(
        before.details,
        name="White tee",
        warmth=2,
        dress_codes=frozenset({DressCode.CASUAL, DressCode.SMART_CASUAL}),
        colors=("white",),
        waterproof=True,
    )
    assert f"{ids['tee'][:SHORT]}  top        White tee  warmth 2  casual, smart-casual" in (
        cli("items").out.splitlines()
    )


def test_edit_with_nothing_to_change_leaves_the_item_as_it_was(
    cli: Cli, ids: dict[str, str], tmp_path: Path
) -> None:
    before = _stored(tmp_path, ids["coat"])

    result = cli("edit", "coat", "--waterproof", "--warmth", "4")

    assert (result.code, result.out) == (0, "coat is unchanged\n")
    assert _stored(tmp_path, ids["coat"]) == before


def test_edit_clears_what_its_no_options_name(
    cli: Cli, ids: dict[str, str], tmp_path: Path
) -> None:
    cli("edit", "boots", "--color", "brown", "--color", "black", "--description", "worn in")

    result = cli("edit", "boots", "--no-colors", "--description", "", "--no-waterproof")

    assert result.code == 0
    details = _stored(tmp_path, ids["boots"]).details
    assert (details.colors, details.description, details.waterproof) == ((), "", False)


def test_edit_sets_changes_and_removes_the_wash_cycle(
    cli: Cli, ids: dict[str, str], tmp_path: Path
) -> None:
    def wash() -> WashCycle | None:
        return _stored(tmp_path, ids["sweater"]).details.wash

    half = cli("edit", "sweater", "--wash-days", "2")
    assert (half.code, wash()) == (1, None)
    assert half.err == "error: --wash-wears and --wash-days go together\n"

    cli("edit", "sweater", "--wash-wears", "3", "--wash-days", "1")
    assert wash() == WashCycle(3, 1)
    cli("edit", "sweater", "--wash-days", "2")
    assert wash() == WashCycle(3, 2)
    assert cli("edit", "sweater", "--no-wash", "--wash-wears", "2").code == 1
    cli("edit", "sweater", "--no-wash")
    assert wash() is None


def test_edit_replaces_the_photo_after_the_same_checks_as_add(
    cli: Cli, ids: dict[str, str], tmp_path: Path
) -> None:
    notes = tmp_path / "jeans.txt"
    notes.write_text("jeans")
    photo = tmp_path / "jeans-new.png"
    photo.write_bytes(_png(15))
    before = _stored(tmp_path, ids["jeans"])

    refused = cli("edit", "jeans", "--photo", str(notes))
    unchanged = _stored(tmp_path, ids["jeans"])
    replaced = cli("edit", "jeans", "--photo", str(photo))

    assert (refused.code, refused.out) == (1, "")
    assert refused.err.startswith("error: ")
    assert unchanged == before
    assert (replaced.code, replaced.out) == (0, "edited jeans\n")
    after = _stored(tmp_path, ids["jeans"])
    assert after.photo != before.photo
    assert after.details == before.details


def test_edit_refuses_a_value_an_item_cannot_have(
    cli: Cli, ids: dict[str, str], tmp_path: Path
) -> None:
    before = _stored(tmp_path, ids["tee"])

    result = cli("edit", "tee", "--warmth", "9")

    assert (result.code, result.err) == (1, "error: warmth must be 1 to 5, got 9\n")
    assert _stored(tmp_path, ids["tee"]) == before


def test_an_item_is_named_by_its_name_in_any_case(cli: Cli, ids: dict[str, str]) -> None:
    cli("edit", "coat", "--name", "Rain Coat")

    assert cli("retire", "rain coat").out.startswith("retired Rain Coat;")
    assert not any("Rain Coat" in line for line in cli("items").out.splitlines())


def test_a_name_that_several_items_share_is_an_error_that_lists_them(
    cli: Cli, ids: dict[str, str]
) -> None:
    cli("edit", "sweater", "--name", "Tee")

    result = cli("retire", "tee")

    assert result.code == 1
    assert result.err.startswith("error: 'tee' matches several items: ")
    assert f"{ids['tee'][:SHORT]} tee" in result.err
    assert f"{ids['sweater'][:SHORT]} Tee" in result.err
    assert len(cli("items").out.splitlines()) == len(WARDROBE)


def test_a_retired_item_is_listed_apart_and_can_be_restored(cli: Cli, ids: dict[str, str]) -> None:
    cli("retire", "tee")

    retired = cli("items", "--retired")
    active = cli("unretire", "jeans")
    restored = cli("unretire", "TEE")

    assert retired.out == f"{ids['tee'][:SHORT]}  top        tee  warmth 1  casual\n"
    assert (active.code, active.err) == (1, "error: no retired item matches 'jeans'\n")
    assert (restored.code, restored.out) == (0, "restored tee\n")
    assert cli("items", "--retired").out == "no retired items\n"
    assert len(cli("items").out.splitlines()) == len(WARDROBE)


def test_only_an_item_with_a_wash_cycle_can_be_washed(
    cli: Cli, ids: dict[str, str], tmp_path: Path
) -> None:
    photo = tmp_path / "shirt.png"
    photo.write_bytes(_png(10))
    cli(
        "add", "shirt", "--category", "top", "--warmth", "2", "--dress-code", "business",
        "--photo", str(photo), "--wash-wears", "2", "--wash-days", "1",
    )  # fmt: skip

    assert cli("wash", "shirt", "--date", DAY).out == f"washed shirt on {DAY}\n"
    assert cli("wash", ids["coat"], "--date", DAY).code == 1


def test_the_weather_without_a_location_is_unavailable(cli: Cli) -> None:
    result = cli("weather", "--date", DAY)

    assert (result.code, result.out) == (0, "weather unavailable: no location configured\n")


def test_a_wrong_date_is_an_error(cli: Cli) -> None:
    result = cli("today", "--date", "2026-12-32")

    assert (result.code, result.out) == (1, "")
    assert result.err.startswith("error: ")


def test_a_wardrobe_that_makes_no_outfit_says_what_one_needs(cli: Cli) -> None:
    result = cli("today", "--date", DAY)

    assert (result.code, result.out) == (1, "")
    assert result.err == (
        "error: your wardrobe makes no outfit for the day; each outfit needs a top and a"
        " bottom, or a one-piece, and a pair of shoes\n"
    )


def _add(cli: Cli, tmp_path: Path, name: str, category: str) -> None:
    photo = tmp_path / f"{name}.png"
    photo.write_bytes(_png(len(name)))
    result = cli("add", name, "--category", category, "--warmth", "3", "--dress-code", "casual",
                 "--photo", str(photo))  # fmt: skip
    assert result.code == 0


def test_a_wardrobe_of_one_outfit_offers_it_and_says_what_to_add(cli: Cli, tmp_path: Path) -> None:
    for name, category in [("tee", "top"), ("jeans", "bottom"), ("sneakers", "shoes")]:
        _add(cli, tmp_path, name, category)

    today = cli("today", "--date", DAY)
    reroll = cli("reroll", "--date", DAY)
    choose = cli("choose", "2", "--date", DAY)

    assert (today.code, today.outfits) == (0, ["tee, jeans, sneakers"])
    assert today.out.splitlines()[-1] == (
        "your wardrobe makes only 1 outfit for the day;"
        " add 2 more pieces of clothing (not accessories) to get three"
    )
    assert (reroll.code, reroll.err) == (
        1,
        f"error: you have seen every outfit your wardrobe makes for {DAY}\n",
    )
    assert (choose.code, choose.err) == (1, "error: only outfit 1 is on offer, not 2\n")


def test_a_wardrobe_missing_a_bottom_says_to_add_one(cli: Cli, tmp_path: Path) -> None:
    for name, category in [("tee", "top"), ("sneakers", "shoes")]:
        _add(cli, tmp_path, name, category)

    result = cli("today", "--date", DAY)

    assert result.err.endswith("; add a bottom or a one-piece to get a first one\n")


def test_a_wrong_command_line_is_a_usage_error(cli: Cli) -> None:
    with pytest.raises(SystemExit) as exit_:
        cli("choose", "4", "--date", DAY)

    assert exit_.value.code == 2


def _settings_not_utf8(data: Path) -> None:
    (data / "settings.json").write_bytes(b'\xff\xfe{"location": {}}')


def _settings_a_folder(data: Path) -> None:
    (data / "settings.json").mkdir()


def _settings_huge_number(data: Path) -> None:
    (data / "settings.json").write_text('{"curation": {"fit_tolerance": 1' + "0" * 400 + "}}")


def _settings_deeply_nested(data: Path) -> None:
    (data / "settings.json").write_text("[" * 100_000 + "]" * 100_000)


def _wardrobe_deeply_nested(data: Path) -> None:
    (data / "wardrobe.json").write_text("[" * 100_000 + "]" * 100_000)


def _wardrobe_a_folder(data: Path) -> None:
    (data / "wardrobe.json").mkdir()


def _day_a_folder(data: Path) -> None:
    (data / "days" / f"{DAY}.json").mkdir(parents=True)


def _photos_a_file(data: Path) -> None:
    (data / "photos").write_text("not a folder")


def _data_dir_a_file(data: Path) -> None:
    data.rmdir()
    data.write_text("not a folder")


@pytest.mark.parametrize(
    ("damage", "command"),
    [
        (_settings_not_utf8, "items"),
        (_settings_a_folder, "items"),
        (_settings_huge_number, "items"),
        (_settings_deeply_nested, "items"),
        (_wardrobe_deeply_nested, "items"),
        (_wardrobe_a_folder, "items"),
        (_day_a_folder, "today"),
        (_photos_a_file, "add"),
        (_data_dir_a_file, "items"),
        (_data_dir_a_file, "add"),
    ],
)
def test_a_damaged_data_folder_is_an_error_not_a_crash(
    cli: Cli, tmp_path: Path, damage: Callable[[Path], None], command: str
) -> None:
    data = tmp_path / "data"
    data.mkdir()
    damage(data)
    photo = tmp_path / "item.png"
    photo.write_bytes(_png(1))
    argv = {
        "items": ["items"],
        "today": ["today", "--date", DAY],
        "add": ["add", "tee", "--category", "top", "--warmth", "1", "--dress-code", "casual",
                "--photo", str(photo)],
    }[command]  # fmt: skip

    result = cli(*argv)

    assert (result.code, result.out) == (1, "")
    assert result.err.startswith("error: ")


def test_an_empty_earlier_day_does_not_stop_today(
    cli: Cli, ids: dict[str, str], tmp_path: Path
) -> None:
    (tmp_path / "data" / "days").mkdir()
    (tmp_path / "data" / "days" / "2020-01-05.json").write_bytes(b"")

    result = cli("today", "--date", DAY)

    assert result.code == 0
    assert len(result.outfits) == 3


def test_a_command_gives_up_while_another_holds_the_data_folder(
    cli: Cli, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr(files, "LOCK_TIMEOUT_S", 0.2)

    with folder_lock(tmp_path / "data"):
        result = cli("items")

    assert (result.code, result.out) == (1, "")
    assert result.err.startswith("error: ")
    assert "try again" in result.err


def test_a_name_that_is_not_valid_text_is_refused_before_anything_is_stored(
    cli: Cli, tmp_path: Path
) -> None:
    photo = tmp_path / "item.png"
    photo.write_bytes(_png(1))
    name = b"gr\xfcn".decode("utf-8", "surrogateescape")

    with pytest.raises(SystemExit) as exit_:
        cli("add", name, "--category", "top", "--warmth", "1", "--dress-code", "casual",
            "--photo", str(photo))  # fmt: skip

    assert exit_.value.code == 2
    assert not (tmp_path / "data" / "photos").exists()


def test_me_sets_the_photo_that_outfit_images_show(cli: Cli, tmp_path: Path) -> None:
    me = _encoded(".jpg", np.full((64, 32, 3), 90, dtype=np.uint8))
    photo = tmp_path / "me.jpg"
    photo.write_bytes(me)

    result = cli("me", str(photo))

    assert result.code == 0
    stored = list((tmp_path / "data" / "user").iterdir())
    assert [path.read_bytes() for path in stored] == [me]


def test_me_refuses_a_file_that_is_not_an_image(cli: Cli, tmp_path: Path) -> None:
    notes = tmp_path / "me.txt"
    notes.write_text("me")

    result = cli("me", str(notes))

    assert result.code == 1
    assert "me.txt is not a BMP, JPEG, PNG, TIFF or WEBP image" in result.err
    assert not (tmp_path / "data" / "user").exists()


@pytest.mark.parametrize(
    ("data", "refusal"),
    [
        (b"hi\n", "shirt.png is not a BMP, JPEG, PNG, TIFF or WEBP image"),
        (b"", "shirt.png is not a BMP, JPEG, PNG, TIFF or WEBP image"),
        (oversized_png(), "shirt.png has more than 64 megapixels; save a smaller copy"),
    ],
)
def test_add_refuses_a_photo_it_cannot_decode(
    cli: Cli, tmp_path: Path, data: bytes, refusal: str
) -> None:
    photo = tmp_path / "shirt.png"
    photo.write_bytes(data)

    result = cli("add", "shirt", "--category", "top", "--warmth", "2", "--dress-code", "casual",
                 "--photo", str(photo))  # fmt: skip

    assert (result.code, result.out) == (1, "")
    assert refusal in result.err
    assert cli("items").out == "no items\n"
    assert not (tmp_path / "data" / "photos").exists()


def test_add_stores_a_large_photo_shrunk(cli: Cli, tmp_path: Path) -> None:
    photo = tmp_path / "coat.png"
    photo.write_bytes(_encoded(".png", np.full((2000, 3000, 3), 90, dtype=np.uint8)))

    result = cli("add", "coat", "--category", "outerwear", "--warmth", "4", "--dress-code",
                 "casual", "--photo", str(photo))  # fmt: skip

    assert result.code == 0
    [stored] = (tmp_path / "data" / "photos").iterdir()
    assert stored.suffix == ".jpg"
    pixels = cv2.imread(str(stored))
    assert pixels is not None
    height, width = pixels.shape[:2]
    assert height * width <= STORED_MAX_PIXELS
    assert abs(width / height - 3 / 2) < 0.01


@pytest.fixture
def bfl(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Iterator[FakeBfl]:
    """A fake BFL API that the app's settings point at, with its key in the environment."""
    monkeypatch.setenv("no_proxy", "*")
    monkeypatch.setenv("BFL_API_KEY", API_KEY)
    with running() as fake:
        settings = tmp_path / "data" / "settings.json"
        settings.parent.mkdir(parents=True, exist_ok=True)
        settings.write_text(json.dumps({"imaging": {"endpoint": fake.base_url}}))
        yield fake


def test_render_starts_the_images_and_collect_stores_them(
    cli: Cli, ids: dict[str, str], bfl: FakeBfl
) -> None:
    bfl.statuses = ["Pending"] * 3 + ["Ready"]  # one answer per check, shared by the jobs

    started = cli("render", "--date", DAY)
    before = cli("images", "--date", DAY)
    first = cli("collect")
    second = cli("collect")
    after = cli("images", "--date", DAY)

    assert (started.code, started.err) == (0, "")
    assert started.out.startswith(f"started 3 image render(s) for {DAY}")
    assert before.out.count("pending, rendering") == 3
    assert (first.code, first.out) == (0, "")
    assert second.out.strip() == "3 image(s) stored, 0 failed, 0 still rendering"
    assert after.out.count(".jpg") == 3
    assert "pending" not in after.out
    assert len(bfl.submitted) == 3


def test_render_again_does_not_start_what_is_under_way(
    cli: Cli, ids: dict[str, str], bfl: FakeBfl
) -> None:
    cli("render", "--date", DAY)

    again = cli("render", "--date", DAY)

    assert again.out.startswith("started 0 image render(s)")
    assert len(bfl.submitted) == 3


def test_render_without_an_api_key_is_an_error(
    cli: Cli, ids: dict[str, str], monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.delenv("BFL_API_KEY", raising=False)

    result = cli("render", "--date", DAY)
    images = cli("images", "--date", DAY)

    assert result.code == 1
    assert "no BFL API key" in result.err
    assert images.out.count("failed: no BFL API key") == 3


def test_a_missing_photo_fails_only_its_outfit(
    cli: Cli, ids: dict[str, str], bfl: FakeBfl, tmp_path: Path
) -> None:
    outfits = [outfit.split(", ") for outfit in cli("today", "--date", DAY).outfits]
    worn_by = {name: [o for o in outfits if name in o] for outfit in outfits for name in outfit}
    name = next(name for name, found in worn_by.items() if len(found) == 1)
    broken = outfits.index(worn_by[name][0])
    wardrobe = json.loads((tmp_path / "data" / "wardrobe.json").read_text())
    for photo in (tmp_path / "data" / "photos").glob(f"{wardrobe[ids[name]]['photo']}.*"):
        photo.unlink()

    result = cli("render", "--date", DAY)
    images = cli("images", "--date", DAY)

    assert result.code == 0
    assert result.out.splitlines() == [
        f"started 2 image render(s) for {DAY}; `collect` stores them",
        f"not started: the photo of {name} cannot be read",
    ]
    states = [line.split(": ", 1)[1] for line in images.out.splitlines()]
    assert states.pop(broken) == f"failed: the photo of {name} cannot be read; `render` tries again"
    assert states == ["pending, rendering"] * 2
    assert len(bfl.submitted) == 2


def test_a_render_left_pending_by_an_older_version_times_out_and_starts_again(
    cli: Cli, ids: dict[str, str], bfl: FakeBfl, tmp_path: Path
) -> None:
    bfl.statuses = ["Pending"]
    cli("render", "--date", DAY)
    renders = tmp_path / "data" / "renders.json"
    jobs = {key: state["job"] for key, state in json.loads(renders.read_text()).items()}
    renders.write_text(json.dumps(jobs))  # as stored before renders had a start time

    collected = cli("collect")
    stored = json.loads(renders.read_text())
    again = cli("render", "--date", DAY)

    assert collected.out.strip() == "0 image(s) stored, 3 failed, 0 still rendering"
    assert {state["failed"] for state in stored.values()} == {"timed_out"}
    assert again.out.startswith("started 3 image render(s)")
    assert len(bfl.submitted) == 6


def test_a_moderated_outfit_is_not_submitted_again(
    cli: Cli, ids: dict[str, str], bfl: FakeBfl
) -> None:
    bfl.statuses = ["Content Moderated"]
    cli("render", "--date", DAY)
    collected = cli("collect")

    again = [cli("render", "--date", DAY) for _ in range(10)]
    images = cli("images", "--date", DAY)

    assert collected.out.strip() == "0 image(s) stored, 3 failed, 0 still rendering"
    assert all(each.out.startswith("started 0 image render(s)") for each in again)
    stopped = "failed: BFL ended the task with Content Moderated; not tried again"
    assert images.out.count(stopped) == 3
    assert len(bfl.submitted) == 3


def test_new_outfits_past_the_daily_budget_are_not_drawn_and_costs_are_kept(
    cli: Cli, ids: dict[str, str], bfl: FakeBfl, tmp_path: Path
) -> None:
    data = tmp_path / "data"
    imaging = {"endpoint": bfl.base_url, "daily_budget_credits": 20}
    (data / "settings.json").write_text(json.dumps({"imaging": imaging}))
    bfl.submit_extra = {"cost": 9}

    first = cli("render", "--date", DAY)
    cli("reroll", "--date", DAY)
    rerolled = cli("render", "--date", DAY)

    assert first.out.startswith(f"started 3 image render(s) for {DAY}")
    assert rerolled.code == 1
    assert "error: no image render started: today's budget of 20 credits is spent" in rerolled.err
    charges = json.loads((data / "costs.json").read_text())
    assert [charge["credits"] for charge in charges] == [9.0] * 3
    assert len(bfl.submitted) == 3


def test_the_api_key_file_in_the_data_folder_is_read(
    cli: Cli, ids: dict[str, str], bfl: FakeBfl, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.delenv("BFL_API_KEY")
    (tmp_path / "data" / "bfl_api_key").write_text(API_KEY + "\n")

    result = cli("render", "--date", DAY)

    assert result.code == 0
    assert set(bfl.poll_keys) <= {API_KEY}
    assert len(bfl.submitted) == 3


@pytest.fixture
def feed(monkeypatch: pytest.MonkeyPatch) -> Iterator[FakeFeed]:
    """A local calendar feed with a dentist's appointment at 09:00 on DAY. The time has no
    zone, so it is 09:00 in any local time."""
    monkeypatch.setenv("no_proxy", "*")
    with serving_feed() as fake:
        fake.body = calendar("SUMMARY:Dentist\nDTSTART:20261217T090000\nDTEND:20261217T100000")
        yield fake


def test_today_curates_for_the_appointments_in_the_calendar_feed(
    cli: Cli, ids: dict[str, str], feed: FakeFeed, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setenv("OUTFIT_PLANNER_CALENDAR_URL", feed.url)

    result = cli("today", "--date", DAY)

    assert (result.code, result.err) == (0, "")
    assert "appointments: 09:00-10:00 Dentist" in result.out.splitlines()


def test_the_calendar_url_file_in_the_data_folder_is_read(
    cli: Cli, ids: dict[str, str], feed: FakeFeed, tmp_path: Path
) -> None:
    (tmp_path / "data" / "calendar_url").write_text(feed.url + "\n")

    result = cli("today", "--date", DAY)

    assert "appointments: 09:00-10:00 Dentist" in result.out.splitlines()


def test_a_calendar_feed_that_refuses_leaves_the_day_without_appointments(
    cli: Cli, ids: dict[str, str], feed: FakeFeed, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setenv("OUTFIT_PLANNER_CALENDAR_URL", feed.url)
    feed.status = 404

    result = cli("today", "--date", DAY)

    assert result.code == 0
    assert "appointments: unavailable" in result.out.splitlines()
    assert len(result.outfits) == 3


def test_a_calendar_url_that_is_not_a_web_address_is_an_error(
    cli: Cli, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setenv("OUTFIT_PLANNER_CALENDAR_URL", "ftp://example.com/calendar.ics")

    result = cli("today", "--date", DAY)

    assert result.code == 1
    assert "calendar URL" in result.err


def test_collect_with_nothing_rendering_prints_nothing(cli: Cli) -> None:
    result = cli("collect")

    assert (result.code, result.out, result.err) == (0, "", "")


def test_schedule_prints_the_entries_for_this_system(cli: Cli) -> None:
    result = cli("schedule", "--at", "07:15", "--every", "5")

    assert result.code == 0
    assert "render" in result.out
    assert "collect" in result.out


@pytest.mark.parametrize("value", ["7", "25:00", "07:60", "noon"])
def test_schedule_refuses_a_time_that_is_not_hh_mm(cli: Cli, value: str) -> None:
    with pytest.raises(SystemExit) as exit_:
        cli("schedule", "--at", value)

    assert exit_.value.code == 2
