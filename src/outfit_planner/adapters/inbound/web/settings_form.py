"""The settings page's form: the settings as rows of inputs, and the form read back into the
raw settings object. The raw object goes through `parse_settings`, so the form needs no rules
of its own: whatever the settings file would refuse, the form refuses with the same words."""

from __future__ import annotations

import re
from collections.abc import Mapping
from dataclasses import dataclass

from outfit_planner.adapters.outbound.imaging.bfl_flux import (
    DEFAULT_SCENES,
    NO_APPOINTMENTS,
    PROMPT_FIELDS,
    BflSettings,
)
from outfit_planner.config import (
    CURATION,
    IMAGING,
    KEYWORDS,
    LOCATION,
    PROMPT_TEMPLATE,
    SCENES,
    Settings,
)
from outfit_planner.domain.curation import DEFAULT_SETTINGS
from outfit_planner.domain.wardrobe import DressCode

SCENE = "scene"
KEYWORD = "keywords"
"""Prefixes of the form fields of a scene and of a dress code's keywords."""
ON = "on"


@dataclass(frozen=True)
class Row:
    """One input: its form name, how to show it, and what it holds now."""

    name: str
    label: str
    hint: str
    kind: str
    """number, text, check, area or select."""
    value: str
    options: tuple[str, ...] = ()


CURATION_ROWS = {
    "warmest_outfit_temp_c": (
        "Warmest outfit up to (°C)",
        "At this temperature the lightest outfits fit best.",
    ),
    "degrees_per_warmth_step": (
        "Degrees per warmth step",
        "How many degrees colder a day must be for an item one warmth step warmer.",
    ),
    "rain_probability": (
        "Rain counts from (%)",
        "A day with at least this chance of rain asks for waterproof items.",
    ),
    "weather_weight": ("Weather weight", "How much the weather counts against your taste."),
    "rain_penalty": (
        "Rain penalty",
        "Points taken off an outfit that is not waterproof on a rainy day.",
    ),
    "dress_code_penalty": (
        "Dress code penalty",
        "Points taken off for each step an outfit is below the day's dress code.",
    ),
    "fit_tolerance": (
        "Fit tolerance",
        "How far an outfit's warmth may be from the day's before it loses points.",
    ),
    "most_chosen_factor": ("Most chosen factor", "Weight of the items you wear most often."),
    "least_chosen_factor": ("Least chosen factor", "Weight of the items you wear least often."),
}
IMAGING_ROWS = {
    "try_on": (
        "Try outfits on your own photo",
        "With a photo of you, FLUX virtual try-on draws the outfit on it and keeps your face, "
        "pose and background. A full-body photo works best. The model, number of reference photos, "
        "size, scenes and prompt below then do not apply. It is not used while scenes follow "
        "your appointments.",
    ),
    "endpoint": ("Endpoint", "The image API's address, https only."),
    "model": (
        "Model",
        "The endpoint name of the model, such as flux-2-pro or flux-3.1-image.",
    ),
    "max_references": (
        "Reference photos",
        "How many item photos go to the model with each outfit.",
    ),
    "width": ("Width", "In pixels, a multiple of 16."),
    "height": ("Height", "In pixels, a multiple of 16."),
    "output_format": ("Image format", "jpeg or png."),
    "safety_tolerance": (
        "Safety tolerance",
        "0 is strictest, 5 is loosest. FLUX 3.1 takes at most 4, so 5 counts as 4 there.",
    ),
    "reference_max_pixels": (
        "Reference size (pixels)",
        "Each photo is shrunk to this many pixels, because the API bills by input size.",
    ),
    "request_timeout_s": ("Request timeout (s)", "How long one request to the API may take."),
    "render_timeout_min": (
        "Render timeout (min)",
        "A picture still not drawn after this long counts as failed.",
    ),
    "daily_budget_credits": (
        "Daily budget (credits)",
        "Once today's pictures cost this much, failed pictures and new outfits are not drawn. "
        "The day's first three always are. BFL bills 100 credits per US dollar.",
    ),
    "prompt_upsampling": ("Let the model expand the prompt", ""),
    "scene_from_appointments": (
        "Set each image in a scene for the day's appointments",
        "Off, every image uses the scene for a day without appointments.",
    ),
}
LOCATION_ROWS = {
    "latitude": ("Latitude", "-90 to 90"),
    "longitude": ("Longitude", "-180 to 180"),
    "timezone": ("Time zone", "A name such as Europe/Berlin."),
}
SCENE_LABELS = {
    NO_APPOINTMENTS: "no appointments",
    **{code.name.lower(): code.name.lower().replace("_", " ") for code in DressCode},
}


@dataclass(frozen=True)
class Sections:
    location: list[Row]
    curation: list[Row]
    keywords: list[Row]
    imaging: list[Row]
    scenes: list[Row]
    prompt: Row
    placeholders: Mapping[str, str]


def values_of(settings: Settings) -> dict[str, str]:
    """The settings as the text each input holds."""
    values: dict[str, str] = {}
    if settings.location is not None:
        for name in LOCATION_ROWS:
            values[f"{LOCATION}.{name}"] = str(getattr(settings.location, name))
    for name in CURATION_ROWS:
        values[f"{CURATION}.{name}"] = str(getattr(settings.curation, name))
    for code, words in settings.curation.dress_code_keywords.items():
        values[f"{KEYWORD}.{code.name.lower()}"] = ", ".join(words)
    for name in IMAGING_ROWS:
        value = getattr(settings.imaging, name)
        values[f"{IMAGING}.{name}"] = (
            (ON if value else "") if isinstance(value, bool) else str(value)
        )
    for key in DEFAULT_SCENES:
        values[f"{SCENE}.{key}"] = settings.imaging.scenes.get(key) or DEFAULT_SCENES[key]
    values[f"{IMAGING}.{PROMPT_TEMPLATE}"] = settings.imaging.prompt_template
    return values


def sections(values: Mapping[str, str]) -> Sections:
    """The rows of the page, holding `values` (those of the settings, or of a refused form)."""
    defaults = BflSettings()

    def rows(prefix: str, table: dict[str, tuple[str, str]], sample: object) -> list[Row]:
        return [
            Row(
                f"{prefix}.{name}",
                label,
                hint,
                _kind(getattr(sample, name, "")),
                values.get(f"{prefix}.{name}", ""),
            )
            for name, (label, hint) in table.items()
        ]

    imaging = rows(IMAGING, IMAGING_ROWS, defaults)
    imaging = [
        Row(row.name, row.label, row.hint, "select", row.value, ("jpeg", "png"))
        if row.name == f"{IMAGING}.output_format"
        else row
        for row in imaging
    ]
    return Sections(
        location=[
            Row(
                row.name,
                row.label,
                row.hint,
                "text" if row.name.endswith("timezone") else "number",
                row.value,
            )
            for row in rows(LOCATION, LOCATION_ROWS, object())
        ],
        curation=rows(CURATION, CURATION_ROWS, DEFAULT_SETTINGS),
        keywords=[
            Row(
                f"{KEYWORD}.{code.name.lower()}",
                code.name.lower().replace("_", " ").capitalize(),
                "",
                "text",
                values.get(f"{KEYWORD}.{code.name.lower()}", ""),
            )
            for code in reversed(DressCode)
        ],
        imaging=imaging,
        scenes=[
            Row(
                f"{SCENE}.{key}",
                SCENE_LABELS[key].capitalize(),
                "",
                "text",
                values.get(f"{SCENE}.{key}", ""),
            )
            for key in DEFAULT_SCENES
        ],
        prompt=Row(
            f"{IMAGING}.{PROMPT_TEMPLATE}",
            "Prompt",
            "",
            "area",
            values.get(f"{IMAGING}.{PROMPT_TEMPLATE}", ""),
        ),
        placeholders=PROMPT_FIELDS,
    )


def raw_of(form: Mapping[str, str]) -> dict[str, object]:
    """The form as the raw settings object. An empty input leaves its setting out, so it keeps
    its default; text that is no number stays text, and `parse_settings` refuses it."""
    curation: dict[str, object] = {}
    for name in CURATION_ROWS:
        text = form.get(f"{CURATION}.{name}", "").strip()
        if text:
            curation[name] = _number(text)
    curation[KEYWORDS] = _keywords(form)
    defaults = BflSettings()
    imaging: dict[str, object] = {}
    for name in IMAGING_ROWS:
        text = form.get(f"{IMAGING}.{name}", "").strip()
        default = getattr(defaults, name)
        if isinstance(default, bool):
            imaging[name] = text == ON
        elif text:
            imaging[name] = text if isinstance(default, str) else _number(text)
    imaging[SCENES] = {
        key: text for key in DEFAULT_SCENES if (text := form.get(f"{SCENE}.{key}", "").strip())
    }
    template = form.get(f"{IMAGING}.{PROMPT_TEMPLATE}", "").replace("\r\n", "\n").strip()
    if template:
        imaging[PROMPT_TEMPLATE] = template
    raw: dict[str, object] = {CURATION: curation, IMAGING: imaging}
    place = {name: form.get(f"{LOCATION}.{name}", "").strip() for name in LOCATION_ROWS}
    if any(place.values()):
        raw[LOCATION] = {
            "latitude": _number(place["latitude"]),
            "longitude": _number(place["longitude"]),
            "timezone": place["timezone"],
        }
    return raw


def in_labels(message: str) -> str:
    """A refusal from `parse_settings` with each setting's name replaced by its label on the
    page, so the user is told about the input they see and not about the settings file."""
    labels = {
        name: label
        for table in (CURATION_ROWS, IMAGING_ROWS, LOCATION_ROWS)
        for name, (label, _hint) in table.items()
    }
    names = "|".join(sorted(labels, key=len, reverse=True))
    return re.sub(
        rf"\b(?:(?:{CURATION}|{IMAGING}|{LOCATION})\.)?({names})\b",
        lambda found: labels[found.group(1)],
        message,
    )


def _keywords(form: Mapping[str, str]) -> dict[str, list[str]]:
    """Each dress code's words, the strictest code first: the curator takes the first code
    whose words are in an appointment's title, so a title with a formal and a sport word
    asks for the formal one. A code without words is left out."""
    words = {
        code.name.lower(): [
            word.strip()
            for word in form.get(f"{KEYWORD}.{code.name.lower()}", "").split(",")
            if word.strip()
        ]
        for code in reversed(DressCode)
    }
    return {code: listed for code, listed in words.items() if listed}


def _number(text: str) -> int | float | str:
    for kind in (int, float):
        try:
            return kind(text)
        except ValueError:
            continue
    return text


def _kind(sample: object) -> str:
    if isinstance(sample, bool):
        return "check"
    return "text" if isinstance(sample, str) else "number"
