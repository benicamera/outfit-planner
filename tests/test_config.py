import json
from pathlib import Path

import pytest

from outfit_planner.config import load_settings, parse_settings, save_settings
from outfit_planner.domain.curation import DEFAULT_SETTINGS, CurationSettings
from outfit_planner.domain.errors import InvalidSettings
from outfit_planner.domain.wardrobe import DressCode


def test_saved_settings_load_back_equal(tmp_path: Path) -> None:
    settings = CurationSettings(
        taste_weight=4.0,
        variety_days=5,
        dress_code_keywords={DressCode.BUSINESS: ("kundentermin", "messe")},
    )
    path = tmp_path / "settings.json"

    save_settings(path, settings)

    assert load_settings(path) == settings
    assert not (tmp_path / "settings.json.tmp").exists()


def test_saving_twice_overwrites(tmp_path: Path) -> None:
    path = tmp_path / "settings.json"
    save_settings(path, DEFAULT_SETTINGS)

    save_settings(path, CurationSettings(rain_penalty=5.0))

    assert load_settings(path).rain_penalty == 5.0


def test_missing_fields_keep_their_defaults() -> None:
    assert parse_settings({}) == DEFAULT_SETTINGS
    assert parse_settings({"curation": {"taste_days": 14}}) == CurationSettings(taste_days=14)


def test_keywords_in_the_file_replace_the_whole_default_table() -> None:
    settings = parse_settings({"curation": {"dress_code_keywords": {"sport": ["laufen"]}}})

    assert settings.dress_code_keywords == {DressCode.SPORT: ("laufen",)}


def test_whole_numbers_are_accepted_for_weights() -> None:
    assert parse_settings({"curation": {"taste_weight": 3}}).taste_weight == 3.0


@pytest.mark.parametrize(
    "raw",
    [
        [],
        {"curation": []},
        {"curation": {"taste_wieght": 3.0}},
        {"curation": {"taste_weight": "high"}},
        {"curation": {"taste_weight": True}},
        {"curation": {"variety_days": 2.5}},
        {"curation": {"rain_probability": 120}},
        {"curation": {"dress_code_keywords": {"black_tie": ["gala"]}}},
        {"curation": {"dress_code_keywords": {"formal": "gala"}}},
    ],
)
def test_a_wrong_file_is_rejected(raw: object) -> None:
    with pytest.raises(InvalidSettings):
        parse_settings(raw)


def test_a_file_that_is_not_json_is_rejected(tmp_path: Path) -> None:
    path = tmp_path / "settings.json"
    path.write_text("{curation: ", encoding="utf-8")

    with pytest.raises(InvalidSettings):
        load_settings(path)


def test_the_file_is_readable_json(tmp_path: Path) -> None:
    path = tmp_path / "settings.json"

    save_settings(path, DEFAULT_SETTINGS)

    saved = json.loads(path.read_text(encoding="utf-8"))
    assert saved["curation"]["taste_days"] == 28
    assert saved["curation"]["dress_code_keywords"]["smart_casual"][0] == "dinner"
