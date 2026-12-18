import json
import socket
import threading
import time
import urllib.parse
from collections.abc import Iterator
from dataclasses import dataclass, field
from http.server import BaseHTTPRequestHandler, HTTPServer

import pytest

from outfit_planner.adapters.outbound.weather.open_meteo import (
    MAX_BODY_BYTES,
    OpenMeteoWeather,
    parse_forecast,
)
from outfit_planner.application.ports import SourceUnavailable
from outfit_planner.domain.context import DailyWeather
from tests.builders import DAY

BERLIN = (52.52, 13.41, "Europe/Berlin")


def response(**daily: list[object]) -> dict[str, object]:
    """An Open-Meteo daily forecast for Berlin on DAY, with any column replaced."""
    columns: dict[str, list[object]] = {
        "time": ["2026-12-17"],
        "temperature_2m_min": [-1.2],
        "temperature_2m_max": [3.4],
        "precipitation_probability_max": [35],
        "wind_speed_10m_max": [14.8],
        "weather_code": [3],
    }
    return {
        "latitude": 52.52,
        "longitude": 13.419998,
        "generationtime_ms": 0.06,
        "utc_offset_seconds": 3600,
        "timezone": "Europe/Berlin",
        "timezone_abbreviation": "GMT+1",
        "elevation": 38.0,
        "daily_units": {
            "time": "iso8601",
            "temperature_2m_min": "°C",
            "temperature_2m_max": "°C",
            "precipitation_probability_max": "%",
            "wind_speed_10m_max": "km/h",
            "weather_code": "wmo code",
        },
        "daily": columns | daily,
    }


@dataclass
class FakeOpenMeteo:
    """A local server that answers every GET with `status` and `body`."""

    base_url: str = ""
    status: int = 200
    body: bytes = json.dumps(response()).encode()
    paths: list[str] = field(default_factory=list[str])


@pytest.fixture(autouse=True)
def no_proxy(monkeypatch: pytest.MonkeyPatch) -> None:
    """The servers here are local, so a proxy set in the environment must not see them."""
    monkeypatch.setenv("no_proxy", "*")


@pytest.fixture
def server() -> Iterator[FakeOpenMeteo]:
    fake = FakeOpenMeteo()

    class Handler(BaseHTTPRequestHandler):
        def do_GET(self) -> None:
            fake.paths.append(self.path)
            self.send_response(fake.status)
            self.send_header("Content-Type", "application/json")
            self.end_headers()
            self.wfile.write(fake.body)

        def log_message(self, format: str, *args: object) -> None:
            pass

    httpd = HTTPServer(("127.0.0.1", 0), Handler)
    fake.base_url = f"http://127.0.0.1:{httpd.server_port}/v1/forecast"
    thread = threading.Thread(target=httpd.serve_forever, args=(0.01,), daemon=True)
    thread.start()
    yield fake
    httpd.shutdown()
    httpd.server_close()


def test_forecast_asks_for_the_day_at_the_place(server: FakeOpenMeteo) -> None:
    weather = OpenMeteoWeather(*BERLIN, base_url=server.base_url)

    forecast = weather.forecast(DAY)

    assert forecast == DailyWeather(-1.2, 3.4, 35, 14.8, "overcast")
    [path] = server.paths
    url = urllib.parse.urlsplit(path)
    assert url.path == "/v1/forecast"
    assert urllib.parse.parse_qs(url.query) == {
        "latitude": ["52.52"],
        "longitude": ["13.41"],
        "timezone": ["Europe/Berlin"],
        "start_date": ["2026-12-17"],
        "end_date": ["2026-12-17"],
        "daily": [
            "temperature_2m_min,temperature_2m_max,precipitation_probability_max,"
            "wind_speed_10m_max,weather_code"
        ],
    }


def test_a_refusal_is_unavailable_with_its_reason(server: FakeOpenMeteo) -> None:
    server.status = 400
    reason = "Parameter 'start_date' is out of allowed range from 2026-09-18 to 2027-01-02"
    server.body = json.dumps({"error": True, "reason": reason}).encode()

    with pytest.raises(SourceUnavailable, match="out of allowed range"):
        OpenMeteoWeather(*BERLIN, base_url=server.base_url).forecast(DAY)


@pytest.mark.parametrize(
    "body",
    [
        json.dumps(response(temperature_2m_min=[None])).encode(),
        json.dumps(response(time=["2026-12-18"])).encode(),
        json.dumps(response(wind_speed_10m_max=[True])).encode(),
        json.dumps(response(temperature_2m_min=[5.0], temperature_2m_max=[1.0])).encode(),
        json.dumps({"error": False}).encode(),
        b"<html>Bad Gateway</html>",
    ],
    ids=["null", "wrong day", "bool", "min above max", "no daily", "not json"],
)
def test_a_wrong_answer_is_unavailable(server: FakeOpenMeteo, body: bytes) -> None:
    server.body = body

    with pytest.raises(SourceUnavailable):
        OpenMeteoWeather(*BERLIN, base_url=server.base_url).forecast(DAY)


def test_a_closed_port_is_unavailable() -> None:
    with socket.socket() as probe:
        probe.bind(("127.0.0.1", 0))
        port: int = probe.getsockname()[1]

    with pytest.raises(SourceUnavailable):
        OpenMeteoWeather(*BERLIN, base_url=f"http://127.0.0.1:{port}/").forecast(DAY)


def test_a_server_that_never_answers_is_unavailable() -> None:
    with socket.socket() as silent:
        silent.bind(("127.0.0.1", 0))
        silent.listen()
        port: int = silent.getsockname()[1]
        weather = OpenMeteoWeather(*BERLIN, base_url=f"http://127.0.0.1:{port}/", timeout_s=0.05)

        with pytest.raises(SourceUnavailable):
            weather.forecast(DAY)


def test_an_unknown_weather_code_has_no_summary() -> None:
    assert parse_forecast(response(weather_code=[42]), DAY).summary == ""


def test_a_fractional_probability_becomes_a_whole_percentage() -> None:
    assert parse_forecast(response(precipitation_probability_max=[34.6]), DAY) == DailyWeather(
        -1.2, 3.4, 35, 14.8, "overcast"
    )


def test_a_body_over_the_limit_is_refused(server: FakeOpenMeteo) -> None:
    body = json.dumps(response()).encode()
    server.body = body + b" " * (MAX_BODY_BYTES + 1 - len(body))

    with pytest.raises(SourceUnavailable):
        OpenMeteoWeather(*BERLIN, base_url=server.base_url).forecast(DAY)


def test_a_body_at_the_limit_is_read(server: FakeOpenMeteo) -> None:
    body = json.dumps(response()).encode()
    server.body = body + b" " * (MAX_BODY_BYTES - len(body))

    forecast = OpenMeteoWeather(*BERLIN, base_url=server.base_url).forecast(DAY)

    assert forecast.max_temp_c == 3.4


@pytest.mark.parametrize("bad", ["NaN", "Infinity", "-Infinity", "1e400"])
@pytest.mark.parametrize("column", ["temperature_2m_min", "precipitation_probability_max"])
def test_a_number_that_is_not_finite_is_unavailable(
    server: FakeOpenMeteo, column: str, bad: str
) -> None:
    placeholder: list[object] = [0.0]
    body = json.dumps(response(**{column: placeholder}))
    server.body = body.replace("[0.0]", f"[{bad}]", 1).encode()

    with pytest.raises(SourceUnavailable):
        OpenMeteoWeather(*BERLIN, base_url=server.base_url).forecast(DAY)


def test_a_server_that_drips_its_answer_is_cut_off_at_the_timeout() -> None:
    with socket.socket() as dripping:
        dripping.bind(("127.0.0.1", 0))
        dripping.listen()
        port = dripping.getsockname()[1]

        def drip() -> None:
            connection, _ = dripping.accept()
            with connection:
                connection.recv(4096)
                for byte in b"HTTP/1.1 200 OK\r\nContent-Length: 1000\r\n\r\n" + b" " * 1000:
                    try:
                        connection.sendall(bytes([byte]))
                    except OSError:
                        return
                    time.sleep(0.02)

        threading.Thread(target=drip, daemon=True).start()
        weather = OpenMeteoWeather(*BERLIN, base_url=f"http://127.0.0.1:{port}/", timeout_s=0.3)
        started = time.monotonic()

        with pytest.raises(SourceUnavailable):
            weather.forecast(DAY)
        assert time.monotonic() - started < 2
