import sys
from pathlib import Path

from outfit_planner.adapters.inbound.cli.schedule import schedule_entries


def test_cron_renders_daily_and_collects_every_few_minutes(tmp_path: Path) -> None:
    entries = schedule_entries(tmp_path, "06:30", 5, "linux").splitlines()
    jobs = [line for line in entries if not line.startswith("#")]

    assert len(jobs) == 2
    assert jobs[0].startswith("30 6 * * * ")
    assert jobs[0].endswith(" render >/dev/null")
    assert jobs[1].startswith("*/5 * * * * ")
    assert jobs[1].endswith(" collect")
    assert all(f"-m outfit_planner --data-dir {tmp_path.resolve()}" in job for job in jobs)
    assert all(sys.executable in job for job in jobs)


def test_cron_collects_every_minute_by_default(tmp_path: Path) -> None:
    entries = schedule_entries(tmp_path, "06:30", 1, "darwin")

    assert "\n* * * * * " in entries


def test_cron_quotes_the_data_folder_and_escapes_its_percent_signs(tmp_path: Path) -> None:
    folder = tmp_path / "my 100% data"

    entries = schedule_entries(folder, "06:30", 1, "linux")

    assert f"'{tmp_path.resolve()}/my 100\\% data'" in entries


def test_windows_creates_two_scheduled_tasks(tmp_path: Path) -> None:
    entries = schedule_entries(tmp_path, "06:30", 10, "win32").splitlines()
    tasks = [line for line in entries if line.startswith("schtasks")]

    assert len(tasks) == 2
    assert '/TN "outfit-planner render" /SC DAILY /ST 06:30 /TR ' in tasks[0]
    assert '/TN "outfit-planner collect" /SC MINUTE /MO 10 /TR ' in tasks[1]
    assert tasks[0].endswith(' render"')
    assert tasks[1].endswith(' collect"')
