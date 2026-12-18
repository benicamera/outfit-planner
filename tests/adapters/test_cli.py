import re
from collections.abc import Callable
from dataclasses import dataclass
from pathlib import Path

import pytest

from outfit_planner.adapters.inbound.cli.main import main

DAY = "2026-12-17"
SHORT = 8
PNG = b"\x89PNG\r\n\x1a\n"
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


@pytest.fixture
def cli(tmp_path: Path, capsys: pytest.CaptureFixture[str]) -> Cli:
    def run(*argv: str) -> Result:
        code = main(["--data-dir", str(tmp_path / "data"), *argv])
        out, err = capsys.readouterr()
        return Result(code, out, err)

    return run


@pytest.fixture
def ids(cli: Cli, tmp_path: Path) -> dict[str, str]:
    """Adds the wardrobe and returns each item's id by name."""
    added: dict[str, str] = {}
    for name, category, warmth, *flags in WARDROBE:
        photo = tmp_path / f"{name}.png"
        photo.write_bytes(PNG + name.encode())
        result = cli(
            "add", name, "--category", category, "--warmth", warmth, "--dress-code", "casual",
            "--photo", str(photo), *flags,
        )  # fmt: skip
        assert (result.code, result.err) == (0, "")
        added[name] = result.out.strip()
    return added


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


def test_another_worn_outfit_is_shown_by_its_item_prefixes(
    cli: Cli, ids: dict[str, str], tmp_path: Path
) -> None:
    photo = tmp_path / "scarf.png"
    photo.write_bytes(PNG + b"scarf")
    scarf = cli(
        "add", "scarf", "--category", "accessory", "--warmth", "3", "--dress-code", "casual",
        "--photo", str(photo),
    ).out.strip()  # fmt: skip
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

    assert (result.code, result.out) == (0, "retired tee\n")
    listed = cli("items").out.splitlines()
    assert len(listed) == len(WARDROBE) - 1
    assert f"{ids['jeans'][:SHORT]}  bottom     jeans  warmth 3  casual" in listed
    assert not any(" tee " in line for line in listed)


def test_only_an_item_with_a_wash_cycle_can_be_washed(
    cli: Cli, ids: dict[str, str], tmp_path: Path
) -> None:
    photo = tmp_path / "shirt.jpg"
    photo.write_bytes(b"\xff\xd8\xff")
    shirt = cli(
        "add", "shirt", "--category", "top", "--warmth", "2", "--dress-code", "business",
        "--photo", str(photo), "--wash-wears", "2", "--wash-days", "1",
    ).out.strip()  # fmt: skip

    assert cli("wash", shirt, "--date", DAY).out == f"washed shirt on {DAY}\n"
    assert cli("wash", ids["coat"], "--date", DAY).code == 1


def test_the_weather_without_a_location_is_unavailable(cli: Cli) -> None:
    result = cli("weather", "--date", DAY)

    assert (result.code, result.out) == (0, "weather unavailable: no location configured\n")


def test_a_wrong_date_is_an_error(cli: Cli) -> None:
    result = cli("today", "--date", "2026-12-32")

    assert (result.code, result.out) == (1, "")
    assert result.err.startswith("error: ")


def test_too_small_a_wardrobe_is_an_error(cli: Cli) -> None:
    result = cli("today", "--date", DAY)

    assert result.code == 1
    assert result.err.startswith("error: ")


def test_a_wrong_command_line_is_a_usage_error(cli: Cli) -> None:
    with pytest.raises(SystemExit) as exit_:
        cli("choose", "4", "--date", DAY)

    assert exit_.value.code == 2


def _settings_not_utf8(data: Path) -> None:
    (data / "settings.json").write_bytes(b'\xff\xfe{"location": {}}')


def _settings_a_folder(data: Path) -> None:
    (data / "settings.json").mkdir()


def _settings_huge_number(data: Path) -> None:
    (data / "settings.json").write_text('{"curation": {"taste_weight": 1' + "0" * 400 + "}}")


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
    photo.write_bytes(PNG)
    argv = {
        "items": ["items"],
        "today": ["today", "--date", DAY],
        "add": ["add", "tee", "--category", "top", "--warmth", "1", "--dress-code", "casual",
                "--photo", str(photo)],
    }[command]  # fmt: skip

    result = cli(*argv)

    assert (result.code, result.out) == (1, "")
    assert result.err.startswith("error: ")


def test_a_name_that_is_not_valid_text_is_refused_before_anything_is_stored(
    cli: Cli, tmp_path: Path
) -> None:
    photo = tmp_path / "item.png"
    photo.write_bytes(PNG)
    name = b"gr\xfcn".decode("utf-8", "surrogateescape")

    with pytest.raises(SystemExit) as exit_:
        cli("add", name, "--category", "top", "--warmth", "1", "--dress-code", "casual",
            "--photo", str(photo))  # fmt: skip

    assert exit_.value.code == 2
    assert not (tmp_path / "data" / "photos").exists()


def test_me_sets_the_photo_that_outfit_images_show(cli: Cli, tmp_path: Path) -> None:
    photo = tmp_path / "me.jpg"
    photo.write_bytes(b"\xff\xd8\xffme")

    result = cli("me", str(photo))

    assert result.code == 0
    stored = list((tmp_path / "data" / "user").iterdir())
    assert [path.read_bytes() for path in stored] == [b"\xff\xd8\xffme"]


def test_me_refuses_a_file_that_is_not_an_image(cli: Cli, tmp_path: Path) -> None:
    notes = tmp_path / "me.txt"
    notes.write_text("me")

    result = cli("me", str(notes))

    assert result.code == 1
    assert "not an image" in result.err
