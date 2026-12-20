"""A local stand-in for Open-Meteo's geocoding API, shaped after its documentation
(https://open-meteo.com/en/docs/geocoding-api).

`GET /v1/search?name=...&count=...` answers the places whose name starts with `name`, case
ignored, at most `count` of them, as `{"results": [...], "generationtime_ms": ...}`. When none
matches, `results` is left out, as Open-Meteo does. With `status` set to anything but 200 it
answers `{"error": true, "reason": ...}` with that status instead.
"""

from __future__ import annotations

import json
import threading
import urllib.parse
from collections.abc import Generator
from contextlib import contextmanager
from dataclasses import dataclass, field
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

PLACES: list[dict[str, object]] = [
    {
        "name": "Berlin",
        "latitude": 52.52437,
        "longitude": 13.41053,
        "feature_code": "PPLC",
        "country_code": "DE",
        "timezone": "Europe/Berlin",
        "population": 3426354,
        "country": "Germany",
        "admin1": "Berlin",
    },
    {
        "name": "Berlin",
        "latitude": 44.46867,
        "longitude": -71.18508,
        "feature_code": "PPL",
        "country_code": "US",
        "timezone": "America/New_York",
        "country": "United States",
        "admin1": "New Hampshire",
    },
    {
        "name": "Paris",
        "latitude": 48.85341,
        "longitude": 2.3488,
        "feature_code": "PPLC",
        "country_code": "FR",
        "timezone": "Europe/Paris",
        "country": "France",
        "admin1": "Île-de-France",
    },
    {
        "name": "Paris",
        "latitude": 33.66094,
        "longitude": -95.55551,
        "feature_code": "PPLA2",
        "country_code": "US",
        "timezone": "America/Chicago",
        "country": "United States",
        "admin1": "Texas",
    },
]


@dataclass
class FakeGeocoding:
    base_url: str = ""
    status: int = 200
    reason: str = "Parameter count must be between 1 and 100."
    queries: list[dict[str, str]] = field(default_factory=list[dict[str, str]])
    """The query of each search, one value per parameter."""

    @property
    def search_url(self) -> str:
        return f"{self.base_url}/v1/search"

    def answer(self, query: dict[str, str]) -> dict[str, object]:
        name = query.get("name", "").casefold()
        found = [place for place in PLACES if str(place["name"]).casefold().startswith(name)]
        count = int(query.get("count", "10"))
        answer: dict[str, object] = {"generationtime_ms": 0.6}
        if len(name) >= 2 and found:
            answer["results"] = found[:count]
        return answer


@contextmanager
def running() -> Generator[FakeGeocoding]:
    fake = FakeGeocoding()

    class Handler(BaseHTTPRequestHandler):
        def do_GET(self) -> None:
            target = urllib.parse.urlsplit(self.path)
            query = dict(urllib.parse.parse_qsl(target.query))
            fake.queries.append(query)
            if target.path != "/v1/search":
                self._send(404, {"error": True, "reason": "Not Found"})
            elif fake.status != 200:
                self._send(fake.status, {"error": True, "reason": fake.reason})
            else:
                self._send(200, fake.answer(query))

        def _send(self, status: int, body: object) -> None:
            data = json.dumps(body).encode()
            self.send_response(status)
            self.send_header("Content-Type", "application/json; charset=utf-8")
            self.send_header("Content-Length", str(len(data)))
            self.end_headers()
            self.wfile.write(data)

        def log_message(self, format: str, *args: object) -> None:
            pass

    server = ThreadingHTTPServer(("127.0.0.1", 0), Handler)
    fake.base_url = f"http://127.0.0.1:{server.server_address[1]}"
    thread = threading.Thread(target=server.serve_forever, args=(0.01,), daemon=True)
    thread.start()
    try:
        yield fake
    finally:
        server.shutdown()
        server.server_close()
