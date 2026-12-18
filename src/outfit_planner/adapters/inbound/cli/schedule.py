"""The operating system's scheduler drives the app: no process of ours stays running.

The app is meant for low-end hardware, so it keeps no daemon in memory. Two scheduled
commands do the work: `render` once a day (curate the day and start its image renders) and
`collect` every few minutes (store the images that are ready). `collect` reads one small
file and exits when nothing is under way, so running it every minute costs next to nothing.
This module only prints the entries; the user installs them, so nothing changes their
system behind their back.
"""

from __future__ import annotations

import shlex
import subprocess
import sys
from pathlib import Path


def schedule_entries(data_dir: Path, at: str, every: int, platform: str) -> str:
    """The entries for `platform` (`sys.platform`): crontab lines on Linux and macOS, `schtasks`
    commands on Windows."""
    hour, minute = (int(part) for part in at.split(":"))
    if platform == "win32":
        return _windows(data_dir.resolve(), at, every)
    return _cron(data_dir.resolve(), hour, minute, every)


def _cron(data_dir: Path, hour: int, minute: int, every: int) -> str:
    command = " ".join(
        shlex.quote(part) for part in (sys.executable, "-m", "outfit_planner", "--data-dir")
    )
    # cron turns an unescaped % into a line break
    base = f"{command} {shlex.quote(str(data_dir))}".replace("%", "\\%")
    collect_minutes = "*" if every == 1 else f"*/{every}"
    return "\n".join(
        [
            "# outfit-planner: add these lines with `crontab -e`.",
            "# Cron does not load your shell, so keep the BFL API key in",
            f"# {shlex.quote(str(data_dir / 'bfl_api_key'))} (chmod 600) or set BFL_API_KEY above.",
            "# Curate the day and start its outfit images:",
            f"{minute} {hour} * * * {base} render >/dev/null",
            "# Store the images that are ready (exits at once when none are rendering):",
            f"{collect_minutes} * * * * {base} collect",
        ]
    )


def _windows(data_dir: Path, at: str, every: int) -> str:
    python = Path(sys.executable)
    windowless = python.with_name("pythonw.exe")
    runner = windowless if windowless.exists() else python
    base = subprocess.list2cmdline(
        [str(runner), "-m", "outfit_planner", "--data-dir", str(data_dir)]
    )

    def task(name: str, schedule: str, command: str) -> str:
        action = subprocess.list2cmdline([f"{base} {command}"])
        return f'schtasks /Create /F /TN "outfit-planner {name}" {schedule} /TR {action}'

    return "\n".join(
        [
            "REM outfit-planner: run these in a command prompt to create the scheduled tasks.",
            f"REM Keep the BFL API key in {data_dir / 'bfl_api_key'} or set BFL_API_KEY.",
            task("render", f"/SC DAILY /ST {at}", "render"),
            task("collect", f"/SC MINUTE /MO {every}", "collect"),
        ]
    )
