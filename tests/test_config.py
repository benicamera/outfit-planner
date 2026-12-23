import json
import stat
from pathlib import Path

import pytest

from outfit_planner.adapters.outbound.imaging.bfl_flux import BflSettings
from outfit_planner.config import Location, Settings, load_settings, parse_settings, save_settings
from outfit_planner.domain.curation import CurationSettings
from outfit_planner.domain.errors import InvalidSettings
from outfit_planner.domain.wardrobe import DressCode

BERLIN = Location(52.52, 13.41, "Europe/Berlin")


def test_saved_settings_load_back_equal(tmp_path: Path) -> None:
    settings = Settings(
        CurationSettings(
            most_chosen_factor=2.0,
            least_chosen_factor=0.5,
            dress_code_keywords={DressCode.BUSINESS: ("kundentermin", "messe")},
        ),
        BERLIN,
    )
    path = tmp_path / "settings.json"

    save_settings(path, settings)

    assert load_settings(path) == settings
    assert list(tmp_path.iterdir()) == [path]


def test_saved_settings_are_readable_by_the_user_only(tmp_path: Path) -> None:
    path = tmp_path / "settings.json"
    path.write_text("{}", encoding="utf-8")
    path.chmod(0o644)

    save_settings(path, Settings(location=BERLIN))

    assert stat.S_IMODE(path.stat().st_mode) == 0o600


def test_saving_twice_overwrites(tmp_path: Path) -> None:
    path = tmp_path / "settings.json"
    save_settings(path, Settings(location=BERLIN))

    save_settings(path, Settings(CurationSettings(rain_penalty=5.0)))

    assert load_settings(path) == Settings(CurationSettings(rain_penalty=5.0))


def test_missing_sections_and_fields_keep_their_defaults() -> None:
    assert parse_settings({}) == Settings()
    assert parse_settings({"curation": {"fit_tolerance": 2.5}}) == Settings(
        CurationSettings(fit_tolerance=2.5)
    )


def test_a_location_is_read() -> None:
    raw = {"location": {"latitude": 52.52, "longitude": 13.41, "timezone": "Europe/Berlin"}}

    assert parse_settings(raw) == Settings(location=BERLIN)


def test_whole_degrees_are_accepted_for_a_location() -> None:
    raw = {"location": {"latitude": 52, "longitude": 13, "timezone": "Europe/Berlin"}}

    assert parse_settings(raw).location == Location(52.0, 13.0, "Europe/Berlin")


def test_keywords_in_the_file_replace_the_whole_default_table() -> None:
    settings = parse_settings({"curation": {"dress_code_keywords": {"sport": ["laufen"]}}})

    assert settings.curation.dress_code_keywords == {DressCode.SPORT: ("laufen",)}


def test_whole_numbers_are_accepted_for_weights() -> None:
    assert parse_settings({"curation": {"fit_tolerance": 3}}).curation.fit_tolerance == 3.0


@pytest.mark.parametrize(
    "raw",
    [
        [],
        {"curation": []},
        {"curation": {"fit_tolerence": 3.0}},
        {"curation": {"taste_weight": 2.0}},
        {"curation": {"fit_tolerance": "high"}},
        {"curation": {"fit_tolerance": True}},
        {"curation": {"rain_probability": 50.5}},
        {"curation": {"least_chosen_factor": 2.0}},
        {"curation": {"rain_probability": 120}},
        {"curation": {"dress_code_keywords": {"black_tie": ["gala"]}}},
        {"curation": {"dress_code_keywords": {"formal": "gala"}}},
        {"curaton": {}},
        {"location": "Berlin"},
        {"location": {"latitude": 91, "longitude": 13.41, "timezone": "Europe/Berlin"}},
        {"location": {"latitude": 52.52, "longitude": -181, "timezone": "Europe/Berlin"}},
        {"location": {"latitude": 52.52, "longitude": 13.41, "timezone": "Europe/Bern"}},
        {"location": {"latitude": 52.52, "longitude": 13.41, "timezone": "../etc/passwd"}},
        {"location": {"latitude": 52.52, "longitude": 13.41, "timezone": 1}},
        {"location": {"latitude": "52.52", "longitude": 13.41, "timezone": "Europe/Berlin"}},
        {"location": {"latitude": 52.52, "longitude": 13.41}},
        {"location": {"latitude": 52.52, "longitude": 13.41, "timezone": "UTC", "city": "x"}},
        {"imaging": "flux"},
        {"imaging": {"api_key": "bfl_secret"}},
        {"imaging": {"model": 2}},
        {"imaging": {"width": 768.5}},
        {"imaging": {"width": True}},
        {"imaging": {"width": 770}},
        {"imaging": {"prompt_upsampling": "yes"}},
        {"imaging": {"request_timeout_s": "slow"}},
        {"imaging": {"render_timeout_min": 0}},
        {"imaging": {"render_timeout_min": 1441}},
        {"imaging": {"render_timeout_min": 10.5}},
        {"imaging": {"daily_budget_credits": -1}},
        {"imaging": {"daily_budget_credits": "100"}},
        {"imaging": {"max_references": 9}},
        {"imaging": {"scenes": {"business": 1}}},
        {"imaging": {"scenes": {"party": "on a dance floor"}}},
        {"imaging": {"scenes": []}},
        {"imaging": {"scene_from_appointments": "yes"}},
        {"imaging": {"try_on": "yes"}},
        {"imaging": {"prompt_template": 1}},
        {"imaging": {"prompt_template": ["{items}", 2]}},
        {"imaging": {"prompt_template": "no items here"}},
        {"imaging": {"prompt_template": "{items} {colour}"}},
    ],
)
def test_a_wrong_file_is_rejected(raw: object) -> None:
    with pytest.raises(InvalidSettings):
        parse_settings(raw)


def test_a_wrong_location_is_rejected_when_built() -> None:
    with pytest.raises(InvalidSettings):
        Location(52.52, 13.41, "Mars/Olympus")


def test_a_file_that_is_not_json_is_rejected(tmp_path: Path) -> None:
    path = tmp_path / "settings.json"
    path.write_text("{curation: ", encoding="utf-8")

    with pytest.raises(InvalidSettings):
        load_settings(path)


def test_the_file_is_readable_json(tmp_path: Path) -> None:
    path = tmp_path / "settings.json"

    save_settings(path, Settings(location=BERLIN))

    saved = json.loads(path.read_text(encoding="utf-8"))
    assert saved["curation"]["most_chosen_factor"] == 1.3
    assert saved["curation"]["dress_code_keywords"]["smart_casual"][0] == "dinner"
    assert saved["location"] == {
        "latitude": 52.52,
        "longitude": 13.41,
        "timezone": "Europe/Berlin",
    }


def test_the_imaging_section_is_read() -> None:
    raw = {
        "imaging": {
            "endpoint": "https://api.eu.bfl.ai",
            "model": "flux-2-max",
            "max_references": 6,
            "width": 1024,
            "prompt_upsampling": True,
            "request_timeout_s": 60,
            "render_timeout_min": 45,
            "daily_budget_credits": 250,
            "try_on": False,
            "scene_from_appointments": True,
            "scenes": {"business": "in a glass meeting room"},
        }
    }

    assert parse_settings(raw).imaging == BflSettings(
        endpoint="https://api.eu.bfl.ai",
        model="flux-2-max",
        max_references=6,
        width=1024,
        prompt_upsampling=True,
        request_timeout_s=60.0,
        render_timeout_min=45,
        daily_budget_credits=250.0,
        try_on=False,
        scene_from_appointments=True,
        scenes={"business": "in a glass meeting room"},
    )


def test_saved_imaging_settings_load_back_equal(tmp_path: Path) -> None:
    settings = Settings(imaging=BflSettings(model="flux-2-max", output_format="png"))
    path = tmp_path / "settings.json"

    save_settings(path, settings)

    assert load_settings(path) == settings


def test_a_prompt_template_may_be_a_list_of_lines() -> None:
    raw = {"imaging": {"prompt_template": ["A photo {scene}:", "{items}"]}}

    assert parse_settings(raw).imaging.prompt_template == "A photo {scene}:\n{items}"


def test_the_prompt_template_is_saved_as_lines_and_loads_back_equal(tmp_path: Path) -> None:
    settings = Settings(imaging=BflSettings(prompt_template="A photo {scene}:\n{items}"))
    path = tmp_path / "settings.json"

    save_settings(path, settings)

    saved = json.loads(path.read_text(encoding="utf-8"))
    assert saved["imaging"]["prompt_template"] == ["A photo {scene}:", "{items}"]
    assert load_settings(path) == settings
