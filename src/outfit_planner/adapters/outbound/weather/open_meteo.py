"""The day's forecast from Open-Meteo (https://open-meteo.com), which needs no API key."""

from __future__ import annotations

import http.client
import json
import math
import threading
import urllib.error
import urllib.parse
import urllib.request
from collections.abc import Mapping
from datetime import date
from typing import IO, cast

from outfit_planner.application.ports import SourceUnavailable
from outfit_planner.domain.context import DailyWeather
from outfit_planner.domain.errors import InvalidWeather

MIN_TEMP = "temperature_2m_min"
MAX_TEMP = "temperature_2m_max"
RAIN = "precipitation_probability_max"
WIND = "wind_speed_10m_max"
CODE = "weather_code"
DAILY = (MIN_TEMP, MAX_TEMP, RAIN, WIND, CODE)
MAX_BODY_BYTES = 1024 * 1024
"""A one-day forecast is about 1 KB, so anything near this is not a forecast."""

WEATHER_CODES: Mapping[int, str] = {
    0: "clear sky",
    1: "mainly clear",
    2: "partly cloudy",
    3: "overcast",
    45: "fog",
    48: "rime fog",
    51: "light drizzle",
    53: "drizzle",
    55: "heavy drizzle",
    56: "freezing drizzle",
    57: "freezing drizzle",
    61: "light rain",
    63: "rain",
    65: "heavy rain",
    66: "freezing rain",
    67: "freezing rain",
    71: "light snow",
    73: "snow",
    75: "heavy snow",
    77: "snow grains",
    80: "light rain showers",
    81: "rain showers",
    82: "heavy rain showers",
    85: "snow showers",
    86: "heavy snow showers",
    95: "thunderstorm",
    96: "thunderstorm with hail",
    99: "thunderstorm with hail",
}
"""WMO weather codes as Open-Meteo documents them."""


class OpenMeteoWeather:
    """Satisfies `WeatherProvider`. Open-Meteo's default units, °C and km/h, are the domain's."""

    def __init__(
        self,
        latitude: float,
        longitude: float,
        timezone: str,
        base_url: str = "https://api.open-meteo.com/v1/forecast",
        timeout_s: float = 10,
    ) -> None:
        self.latitude = latitude
        self.longitude = longitude
        self.timezone = timezone
        self.base_url = base_url
        self.timeout_s = timeout_s

    def forecast(self, day: date) -> DailyWeather:
        query = urllib.parse.urlencode(
            {
                "latitude": self.latitude,
                "longitude": self.longitude,
                "timezone": self.timezone,
                "start_date": day.isoformat(),
                "end_date": day.isoformat(),
                "daily": ",".join(DAILY),
            }
        )
        return parse_forecast(_get_json(f"{self.base_url}?{query}", self.timeout_s), day)


class NoWeather:
    """Satisfies `WeatherProvider` when the settings name no location."""

    def forecast(self, day: date) -> DailyWeather:
        raise SourceUnavailable("no location configured")


def parse_forecast(raw: object, day: date) -> DailyWeather:
    """Reads the first day of an Open-Meteo daily forecast, which must be `day`."""
    daily = _object(_object(raw, "the response").get("daily"), "daily")
    sent = _first(daily, "time")
    if sent != day.isoformat():
        raise SourceUnavailable(f"Open-Meteo sent the forecast for {sent}, not {day}")
    value = {name: _number(name, _first(daily, name)) for name in DAILY}
    code = value[CODE]
    try:
        return DailyWeather(
            min_temp_c=value[MIN_TEMP],
            max_temp_c=value[MAX_TEMP],
            precipitation_probability=round(value[RAIN]),
            wind_speed_kmh=value[WIND],
            summary=WEATHER_CODES.get(int(code), "") if code.is_integer() else "",
        )
    except InvalidWeather as error:
        raise SourceUnavailable(f"Open-Meteo sent an impossible forecast: {error}") from error


def _get_json(url: str, timeout_s: float) -> object:
    """Fetches in a daemon thread, so a server that keeps sending slowly cannot hold the
    caller past `timeout_s`: the socket timeout only bounds each read."""
    outcome: list[object] = []

    def fetch() -> None:
        try:
            outcome.append(_fetch_json(url, timeout_s))
        except SourceUnavailable as error:
            outcome.append(error)

    worker = threading.Thread(target=fetch, daemon=True)
    worker.start()
    worker.join(timeout_s)
    if not outcome:
        raise SourceUnavailable(f"Open-Meteo did not answer within {timeout_s:g} s")
    if isinstance(outcome[0], SourceUnavailable):
        raise outcome[0]
    return outcome[0]


def _fetch_json(url: str, timeout_s: float) -> object:
    try:
        with urllib.request.urlopen(url, timeout=timeout_s) as response:
            body = _read_limited(response)
    except urllib.error.HTTPError as error:
        raise SourceUnavailable(f"Open-Meteo answered {error.code}: {_reason(error)}") from error
    except urllib.error.URLError as error:
        raise SourceUnavailable(f"Open-Meteo is unreachable: {error.reason}") from error
    except (OSError, http.client.HTTPException) as error:
        raise SourceUnavailable(f"Open-Meteo is unreachable: {error}") from error
    if body is None:
        raise SourceUnavailable(f"Open-Meteo sent more than {MAX_BODY_BYTES} bytes")
    try:
        return json.loads(body)
    except ValueError as error:
        raise SourceUnavailable(f"Open-Meteo did not answer in JSON: {error}") from error


def _read_limited(response: IO[bytes]) -> bytes | None:
    """The body, or None when it is longer than `MAX_BODY_BYTES`."""
    body = response.read(MAX_BODY_BYTES + 1)
    return None if len(body) > MAX_BODY_BYTES else body


def _reason(error: urllib.error.HTTPError) -> str:
    """Open-Meteo explains a refusal as `{"error": true, "reason": "..."}`."""
    try:
        body: object = json.loads(_read_limited(error) or b"")
    except (ValueError, OSError):
        return str(error.reason)
    reason = cast(dict[str, object], body).get("reason") if isinstance(body, dict) else None
    return reason if isinstance(reason, str) else str(error.reason)


def _object(value: object, where: str) -> dict[str, object]:
    if not isinstance(value, dict):
        raise SourceUnavailable(f"Open-Meteo sent no object for {where}")
    return cast(dict[str, object], value)


def _first(daily: dict[str, object], name: str) -> object:
    column = daily.get(name)
    if not isinstance(column, list) or not column:
        raise SourceUnavailable(f"Open-Meteo sent no daily {name}")
    return cast(list[object], column)[0]


def _number(name: str, value: object) -> float:
    if isinstance(value, bool) or not isinstance(value, int | float) or not math.isfinite(value):
        raise SourceUnavailable(f"Open-Meteo sent {value!r} for {name}, not a number")
    return float(value)
