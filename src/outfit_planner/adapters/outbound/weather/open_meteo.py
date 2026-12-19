"""The day's forecast from Open-Meteo (https://open-meteo.com), which needs no API key."""

from __future__ import annotations

import json
import math
import urllib.parse
from collections.abc import Mapping
from datetime import date
from typing import cast

from outfit_planner.adapters.outbound.http_fetch import fetch
from outfit_planner.application.ports import SourceUnavailable
from outfit_planner.domain.context import DailyWeather
from outfit_planner.domain.errors import InvalidWeather

MIN_TEMP = "temperature_2m_min"
MAX_TEMP = "temperature_2m_max"
RAIN = "precipitation_probability_max"
WIND = "wind_speed_10m_max"
CODE = "weather_code"
SOURCE = "Open-Meteo"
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
        body = fetch(f"{self.base_url}?{query}", SOURCE, self.timeout_s, MAX_BODY_BYTES, _reason)
        try:
            raw: object = json.loads(body)
        except ValueError as error:
            raise SourceUnavailable(f"Open-Meteo did not answer in JSON: {error}") from error
        return parse_forecast(raw, day)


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


def _reason(body: bytes) -> str | None:
    """Open-Meteo explains a refusal as `{"error": true, "reason": "..."}`."""
    try:
        parsed: object = json.loads(body)
    except ValueError:
        return None
    reason = cast(dict[str, object], parsed).get("reason") if isinstance(parsed, dict) else None
    return reason if isinstance(reason, str) else None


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
