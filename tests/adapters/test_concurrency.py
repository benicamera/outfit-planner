import json
import subprocess
import sys
from pathlib import Path

import cv2
import numpy as np

PROCESSES = 4
ADDS = 10

ADD_ITEMS = """
import sys
from outfit_planner.adapters.inbound.cli.main import main

data, photo, worker = sys.argv[1:]
for n in range({adds}):
    code = main([
        "--data-dir", data, "add", f"item-{{worker}}-{{n}}", "--category", "top",
        "--warmth", "2", "--dress-code", "casual", "--photo", photo,
    ])
    if code != 0:
        sys.exit(code)
"""


def test_items_added_by_processes_at_the_same_time_are_all_kept(tmp_path: Path) -> None:
    photo = tmp_path / "item.png"
    ok, png = cv2.imencode(".png", np.full((8, 8, 3), 90, dtype=np.uint8))
    assert ok
    photo.write_bytes(png.tobytes())
    data = tmp_path / "data"
    script = ADD_ITEMS.format(adds=ADDS)
    workers = [
        subprocess.Popen(
            [sys.executable, "-c", script, str(data), str(photo), str(worker)],
            stdout=subprocess.DEVNULL,
            stderr=subprocess.PIPE,
            text=True,
        )
        for worker in range(PROCESSES)
    ]

    errors = [worker.communicate(timeout=120)[1] for worker in workers]

    assert [worker.returncode for worker in workers] == [0] * PROCESSES, errors
    stored = json.loads((data / "wardrobe.json").read_text(encoding="utf-8"))
    names = {item["name"] for item in stored.values()}
    assert names == {f"item-{w}-{n}" for w in range(PROCESSES) for n in range(ADDS)}
