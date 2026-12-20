import json
import re
from datetime import UTC, datetime, timedelta
from pathlib import Path
from zoneinfo import ZoneInfo

import pytest

from outfit_planner.adapters.outbound.persistence.json_files import (
    LONG_AGO,
    CorruptStore,
    JsonCosts,
    JsonRenders,
    JsonSuggestions,
    JsonWardrobe,
)
from outfit_planner.application.ports import (
    Charge,
    FailureReason,
    RenderFailed,
    Rendering,
    RenderJob,
)
from outfit_planner.domain.context import Appointment, DailyWeather
from outfit_planner.domain.curation import RuleBasedCurator
from outfit_planner.domain.errors import ItemNotFound
from outfit_planner.domain.outfit import Outfit, OutfitKey
from outfit_planner.domain.suggestion import DailySuggestion
from outfit_planner.domain.wardrobe import (
    Category,
    ClothingItem,
    DressCode,
    ItemDetails,
    ItemId,
    PhotoRef,
    WashCycle,
)
from tests.builders import DAY, context, ids, item, weather

BERLIN = ZoneInfo("Europe/Berlin")
MEETING = Appointment(
    "Client meeting",
    datetime(2026, 12, 17, 9, tzinfo=BERLIN),
    datetime(2026, 12, 17, 10, 30, tzinfo=BERLIN),
    "Office",
    DressCode.BUSINESS,
)
DINNER = Appointment("Dinner", datetime(2026, 12, 17, 19), datetime(2026, 12, 17, 22))
RAINY = weather(2, 8, rain=60)


def a_day(
    forecast: DailyWeather | None = RAINY,
    appointments: tuple[Appointment, ...] | None = (MEETING, DINNER),
) -> DailySuggestion:
    ctx = context(weather=forecast, appointments=appointments)
    return DailySuggestion.start(ctx, RuleBasedCurator().candidates(ctx))


def test_a_saved_item_reads_back_equal_from_a_fresh_wardrobe(tmp_path: Path) -> None:
    dress = ClothingItem(
        ItemId("a1"),
        ItemDetails(
            "Wrap dress",
            Category.ONE_PIECE,
            2,
            frozenset({DressCode.SMART_CASUAL, DressCode.BUSINESS}),
            colors=("navy", "white"),
            description="knee length, long sleeves",
            waterproof=True,
            wash=WashCycle(wears=2, days=1),
        ),
        PhotoRef("abc123"),
        revision=3,
        washed_on=DAY - timedelta(days=4),
    )
    JsonWardrobe(tmp_path / "wardrobe.json").save(dress)

    fresh = JsonWardrobe(tmp_path / "wardrobe.json")

    assert fresh.get_many([dress.id]) == [dress]
    assert fresh.active_items() == [dress]


def test_a_retired_item_is_kept_but_not_active(tmp_path: Path) -> None:
    path = tmp_path / "wardrobe.json"
    tee, jeans = item("tee", Category.TOP), item("jeans", Category.BOTTOM)
    JsonWardrobe(path).save(tee)
    JsonWardrobe(path).save(jeans)

    JsonWardrobe(path).save(tee.retire())

    fresh = JsonWardrobe(path)
    assert fresh.active_items() == [jeans]
    assert fresh.retired_items() == [tee.retire()]
    assert fresh.get_many([tee.id, jeans.id]) == [tee.retire(), jeans]


def test_a_missing_file_is_an_empty_wardrobe(tmp_path: Path) -> None:
    wardrobe = JsonWardrobe(tmp_path / "wardrobe.json")

    assert wardrobe.active_items() == []
    with pytest.raises(ItemNotFound):
        wardrobe.get_many([ItemId("tee")])


def test_a_missing_item_is_not_found(tmp_path: Path) -> None:
    wardrobe = JsonWardrobe(tmp_path / "wardrobe.json")
    wardrobe.save(item("tee", Category.TOP))

    with pytest.raises(ItemNotFound):
        wardrobe.get_many([ItemId("tee"), ItemId("scarf")])


def test_a_day_with_rerolls_and_another_worn_outfit_reads_back_equal(tmp_path: Path) -> None:
    ctx = context(weather=RAINY, appointments=[MEETING, DINNER])
    day = a_day().reroll(ctx, RuleBasedCurator().candidates(ctx))
    day = day.wear(Outfit(ids("dress", "boots", "coat")))
    JsonSuggestions(tmp_path / "days").save(day)

    assert JsonSuggestions(tmp_path / "days").get(DAY) == day


def test_a_day_with_an_undone_reroll_reads_back_equal(tmp_path: Path) -> None:
    ctx = context(weather=RAINY, appointments=[MEETING, DINNER])
    rerolled = a_day().reroll(ctx, RuleBasedCurator().candidates(ctx))
    JsonSuggestions(tmp_path).save(rerolled.undo_reroll())

    read = JsonSuggestions(tmp_path).get(DAY)

    assert read == rerolled.undo_reroll()
    assert read is not None and read.offered == rerolled.offered


def test_a_day_file_written_before_undo_existed_reads_with_nothing_withdrawn(
    tmp_path: Path,
) -> None:
    day = a_day()
    JsonSuggestions(tmp_path).save(day)
    path = tmp_path / f"{DAY}.json"
    stored = json.loads(path.read_text())
    del stored["withdrawn"]
    path.write_text(json.dumps(stored))

    assert JsonSuggestions(tmp_path).get(DAY) == day


@pytest.mark.parametrize(
    ("forecast", "appointments"),
    [(RAINY, None), (None, ()), (None, None), (RAINY, (MEETING,))],
    ids=["no calendar", "free day", "no sources", "both"],
)
def test_missing_context_stays_distinct_from_empty(
    tmp_path: Path, forecast: DailyWeather | None, appointments: tuple[Appointment, ...] | None
) -> None:
    day = a_day(forecast, appointments).choose(2)
    JsonSuggestions(tmp_path).save(day)

    read = JsonSuggestions(tmp_path).get(DAY)

    assert read == day
    assert read is not None and read.appointments == appointments


def test_saving_a_day_again_replaces_it(tmp_path: Path) -> None:
    suggestions = JsonSuggestions(tmp_path)
    day = a_day()
    suggestions.save(day)

    suggestions.save(day.choose(1))

    assert JsonSuggestions(tmp_path).get(DAY) == day.choose(1)


def test_history_holds_the_earlier_days_oldest_first(tmp_path: Path) -> None:
    suggestions = JsonSuggestions(tmp_path / "days")
    day = a_day()
    for offset in (-1, -30, 0, -9, -2, 1, -40, -3):
        suggestions.save(_on(day, offset))

    history = JsonSuggestions(tmp_path / "days").history_before(DAY)

    expected = [DAY - timedelta(days=n) for n in (40, 30, 9, 3, 2, 1)]
    assert [day.day for day in history] == expected


@pytest.mark.parametrize(
    "name",
    ["2026-12-16.backup.json", "._2026-12-16.json", "2026-12-16 (copy).json", "notes.json"],
)
def test_files_not_named_by_a_date_are_not_history(tmp_path: Path, name: str) -> None:
    suggestions = JsonSuggestions(tmp_path)
    suggestions.save(_on(a_day(), -1))
    (tmp_path / name).write_text("not a day", encoding="utf-8")

    history = suggestions.history_before(DAY)

    assert [day.day for day in history] == [DAY - timedelta(days=1)]


def test_an_unsaved_day_is_none_and_no_folder_is_no_history(tmp_path: Path) -> None:
    suggestions = JsonSuggestions(tmp_path / "days")

    assert suggestions.get(DAY) is None
    assert suggestions.history_before(DAY) == []


@pytest.mark.parametrize(
    "text",
    ["", "{", '{"rounds": []}', '{"rounds": [[["a"]]], "weather": null}', "[]"],
)
def test_a_day_file_that_does_not_decode_is_moved_aside_and_the_day_is_unsaved(
    tmp_path: Path, text: str, caplog: pytest.LogCaptureFixture
) -> None:
    (tmp_path / "2026-12-17.json").write_text(text, encoding="utf-8")

    assert JsonSuggestions(tmp_path).get(DAY) is None

    [aside] = tmp_path.iterdir()
    assert re.fullmatch(r"2026-12-17\.json\.\w+\.damaged", aside.name)
    assert aside.read_text(encoding="utf-8") == text
    assert aside.name in caplog.text


def test_a_damaged_earlier_day_leaves_the_rest_of_the_history(tmp_path: Path) -> None:
    suggestions = JsonSuggestions(tmp_path)
    for offset in (-3, -1):
        suggestions.save(_on(a_day(), offset))
    (tmp_path / "2026-12-15.json").write_bytes(b"")

    history = JsonSuggestions(tmp_path).history_before(DAY)

    assert [day.day for day in history] == [DAY - timedelta(days=3), DAY - timedelta(days=1)]


def test_a_day_file_that_cannot_be_read_is_corrupt(tmp_path: Path) -> None:
    (tmp_path / "2026-12-17.json").mkdir()

    with pytest.raises(CorruptStore, match=r"2026-12-17\.json"):
        JsonSuggestions(tmp_path).get(DAY)


@pytest.mark.parametrize(
    "text",
    ["not json", '{"tee": {"name": "tee"}}', '{"tee": []}'],
)
def test_a_wardrobe_file_that_does_not_decode_is_corrupt(tmp_path: Path, text: str) -> None:
    (tmp_path / "wardrobe.json").write_text(text, encoding="utf-8")

    with pytest.raises(CorruptStore, match=r"wardrobe\.json"):
        JsonWardrobe(tmp_path / "wardrobe.json").active_items()


STARTED = datetime(2026, 12, 17, 6, 30, tzinfo=UTC)
JOB = RenderJob("https://api.bfl.ai/v1/get_result?id=1")


def test_renders_under_way_and_failed_are_kept_until_removed(tmp_path: Path) -> None:
    path = tmp_path / "renders.json"
    failed = RenderFailed(FailureReason.MODERATED, "BFL ended the task", STARTED, attempts=2)
    JsonRenders(path).put(OutfitKey("a"), Rendering(JOB, STARTED))
    JsonRenders(path).put(OutfitKey("b"), Rendering(JOB, STARTED))
    JsonRenders(path).put(OutfitKey("b"), failed)

    JsonRenders(path).remove(OutfitKey("unknown"))
    kept = JsonRenders(path).all()
    JsonRenders(path).remove(OutfitKey("a"))

    assert kept == {OutfitKey("a"): Rendering(JOB, STARTED), OutfitKey("b"): failed}
    assert JsonRenders(path).all() == {OutfitKey("b"): failed}


def test_a_render_saved_without_its_attempts_is_the_first(tmp_path: Path) -> None:
    failed = {"failed": "no_image", "detail": "", "at": STARTED.isoformat()}
    (tmp_path / "renders.json").write_text(json.dumps({"a": failed}), encoding="utf-8")

    assert JsonRenders(tmp_path / "renders.json").all() == {
        OutfitKey("a"): RenderFailed(FailureReason.NO_IMAGE, "", STARTED, attempts=1)
    }


def test_no_render_file_is_no_render_at_all(tmp_path: Path) -> None:
    assert JsonRenders(tmp_path / "renders.json").all() == {}


def test_a_job_saved_without_its_start_counts_as_started_long_ago(tmp_path: Path) -> None:
    (tmp_path / "renders.json").write_text(json.dumps({"a": JOB}), encoding="utf-8")

    assert JsonRenders(tmp_path / "renders.json").all() == {
        OutfitKey("a"): Rendering(JOB, LONG_AGO)
    }


@pytest.mark.parametrize(
    "text",
    [
        "[]",
        '{"a": 1}',
        "{",
        '{"a": {"job": "x", "started": "2026-12-17T06:30:00"}}',
        '{"a": {"failed": "melted", "detail": "", "at": "2026-12-17T06:30:00+00:00"}}',
    ],
)
def test_a_render_file_that_does_not_decode_is_corrupt(tmp_path: Path, text: str) -> None:
    (tmp_path / "renders.json").write_text(text, encoding="utf-8")

    with pytest.raises(CorruptStore, match=r"renders\.json"):
        JsonRenders(tmp_path / "renders.json").all()


def test_charges_are_kept_and_listed_by_day(tmp_path: Path) -> None:
    path = tmp_path / "costs.json"
    first = Charge(DAY, STARTED, OutfitKey("a"), 4.5)
    unknown = Charge(DAY, STARTED, OutfitKey("b"), None)
    later = Charge(DAY + timedelta(days=1), STARTED + timedelta(days=1), OutfitKey("a"), 9.0)

    for charge in (first, unknown, later):
        JsonCosts(path).add(charge)

    assert JsonCosts(path).charges_on(DAY) == [first, unknown]
    assert JsonCosts(path).charges_on(DAY + timedelta(days=1)) == [later]
    assert json.loads(path.read_text(encoding="utf-8"))[0] == {
        "day": DAY.isoformat(),
        "at": STARTED.isoformat(),
        "outfit": "a",
        "credits": 4.5,
    }


def test_no_cost_file_is_no_charge_at_all(tmp_path: Path) -> None:
    assert JsonCosts(tmp_path / "costs.json").charges_on(DAY) == []


@pytest.mark.parametrize("text", ["{}", "[1]", '[{"day": "2026-12-17"}]', "["])
def test_a_cost_file_that_does_not_decode_is_corrupt(tmp_path: Path, text: str) -> None:
    (tmp_path / "costs.json").write_text(text, encoding="utf-8")

    with pytest.raises(CorruptStore, match=r"costs\.json"):
        JsonCosts(tmp_path / "costs.json").charges_on(DAY)


def _on(day: DailySuggestion, offset: int) -> DailySuggestion:
    """The same rounds on another day."""
    return DailySuggestion(DAY + timedelta(days=offset), day.rounds, day.weather, None)
