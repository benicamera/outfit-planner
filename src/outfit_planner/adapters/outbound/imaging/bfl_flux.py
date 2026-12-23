"""Outfit images from the Black Forest Labs API (https://api.bfl.ai).

With a photo of the user, FLUX virtual try-on draws the outfit on that photo, following
https://docs.bfl.ai/flux_tools/flux_vto: the item photos are merged on one white canvas and the
prompt names each garment. It keeps the photo's own background, so it is not used while scenes
follow the appointments. Every other image comes from the configured model, FLUX.2 [pro] by
default or FLUX 3.1, with the photos as separate reference images.

The API is asynchronous: a POST to the model's endpoint answers `{"id", "polling_url"}`, the
polling URL answers `{"status": "Pending"}` until it answers `{"status": "Ready", "result":
{"sample": <url>}}`, and the sample URL is a signed link that expires after about ten minutes.
The adapter never waits for it: `start` submits and returns the polling URL as an opaque job
token, and `check` asks once and downloads the image when it is ready. A scheduler calls
`check` again later, so no process sleeps while BFL works.
"""

from __future__ import annotations

import base64
import hashlib
import http.client
import json
import logging
import math
import string
import urllib.error
import urllib.parse
import urllib.request
from collections.abc import Callable, Mapping, Sequence
from dataclasses import dataclass, field
from typing import IO, cast

from outfit_planner.adapters.outbound.imaging.collage import collage
from outfit_planner.adapters.outbound.imaging.shrink import UnusablePhoto, shrink
from outfit_planner.application.ports import (
    ApiKeyRefused,
    Image,
    ImageGenerationFailed,
    ImageModerated,
    RenderJob,
    Submission,
)
from outfit_planner.domain.errors import InvalidSettings
from outfit_planner.domain.wardrobe import Category, ClothingItem, DressCode

logger = logging.getLogger(__name__)

TRY_ON_PATH = "flux-tools/vto-v2"
MAX_INPUT_IMAGES = 8
"""The configured FLUX.2 endpoints take `input_image` through `input_image_8`."""
FLUX_31_IMAGE = "flux-3.1-image"
FLUX_31_MIN_PIXELS = 250_000
FLUX_31_MIN_SIDE = 177
FLUX_31_MAX_ASPECT = 8
FLUX_31_MAX_SAFETY_TOLERANCE = 4
"""FLUX 3.1 refuses 5, which FLUX.2 and the try-on take."""
MAX_REASON_CHARS = 300
MAX_PIXELS = 4 * 1024 * 1024
MAX_JSON_BYTES = 1024 * 1024
MAX_IMAGE_BYTES = 32 * 1024 * 1024
"""A 4 MP PNG is at most about 16 MB, so anything bigger is not the image."""
MAX_SAFETY_TOLERANCE = 5
"""The API takes 0 (strictest) to 6, but 6 only with an approved moderation policy."""
MAX_RENDER_TIMEOUT_MIN = 24 * 60
LOCAL_HOSTS = frozenset({"localhost", "127.0.0.1", "::1"})
"""The only hosts the API key may go to over plain HTTP: a local stand-in for the API."""

READY = "Ready"
RUNNING = frozenset({"Pending", "Reasoning", "Generating"})
"""Statuses of a task still at work, per the API's `StatusResponse` schema."""
FAILED = frozenset(
    {
        "Error",
        "Request Moderated",
        "Content Moderated",
        "Task not found",
        "No Card Generated",
        "Failed",
    }
)
"""Statuses that end a task without an image: the API's `StatusResponse` schema, plus
`Failed`, which BFL's own polling examples check for. Any status in neither set is polled
again until the deadline, so a new intermediate status does not fail a running render."""
MODERATED = frozenset({"Request Moderated", "Content Moderated"})
"""The statuses of `FAILED` that refuse the request or its image as unsafe: the same request,
seed included, is refused again."""

MEDIA_TYPES = {"jpeg": "image/jpeg", "png": "image/png"}

# Shown first in the prompt and given first a reference slot; accessories come last, so they
# are the photos left out when an outfit has more items than the model takes references.
ORDER = (
    Category.ONE_PIECE,
    Category.TOP,
    Category.BOTTOM,
    Category.OUTERWEAR,
    Category.SHOES,
    Category.ACCESSORY,
)


NO_APPOINTMENTS = "none"
"""The key of `BflSettings.scenes` for a day without appointments."""

DEFAULT_SCENES: Mapping[str, str] = {
    NO_APPOINTMENTS: "in a bright, neutral photo studio",
    DressCode.SPORT.name.lower(): "outdoors in a park, ready for a workout",
    DressCode.CASUAL.name.lower(): "on a relaxed city street",
    DressCode.SMART_CASUAL.name.lower(): "in a stylish café",
    DressCode.BUSINESS.name.lower(): "in a modern office",
    DressCode.FORMAL.name.lower(): "at an elegant evening reception",
}
"""Where the image is set: one scene per dress code the day's appointments ask for."""

DEFAULT_PROMPT_TEMPLATE = (
    "A full-body fashion photo. {wearer} stands {scene}, facing the camera, head to toe in "
    "frame, wearing exactly these clothes and nothing else that is visible:\n"
    "{items}\n"
    "{keep_person}Reproduce each referenced garment faithfully: same colour, pattern, cut, "
    "material and details as in its image. Show no other garments, no logos or text, and no "
    "mannequin or hanger."
)
"""The prompt sent to the model. `BflSettings.prompt_template` may replace it."""

PROMPT_FIELDS: Mapping[str, str] = {
    "wearer": 'who wears the outfit: "The person from image 1" or "One adult"',
    "scene": "where the image is set, from `scenes`",
    "items": 'one line per item, "- <category>: <name>, exactly as shown in image <n>"',
    "keep_person": "with a photo of the user, an instruction to keep their looks; else empty",
}
"""The placeholders a prompt template may use, in braces; `{items}` is required, since it
ties each item to its reference image. A literal brace is written twice: `{{` or `}}`."""
REQUIRED_PROMPT_FIELDS = frozenset({"items"})


@dataclass(frozen=True)
class BflSettings:
    """Everything about the BFL adapter that the settings file may change. The API key is
    a secret, so it is not here: the composition root takes it from the environment."""

    endpoint: str = "https://api.bfl.ai"
    try_on: bool = True
    """Draw the outfit on the user's photo, when there is one, with FLUX virtual try-on. The
    model, reference count, size, scenes and prompt below then do not apply. Without effect
    while `scene_from_appointments` is on: a try-on keeps the photo's own background."""
    model: str = "flux-2-pro"
    max_references: int = MAX_INPUT_IMAGES
    width: int = 768
    height: int = 1024
    output_format: str = "jpeg"
    prompt_upsampling: bool = False
    safety_tolerance: int = 2
    reference_max_pixels: int = 1024 * 1024
    """Each reference photo is shrunk to this many pixels: BFL bills input megapixels."""
    request_timeout_s: float = 30
    render_timeout_min: int = 30
    """A render still not done after this many minutes counts as failed."""
    daily_budget_credits: float = 100.0
    """Once the renders started today cost this many credits (BFL bills 100 per US dollar), no
    retry and no picture of a new round starts. The day's first three always start."""
    scene_from_appointments: bool = False
    """Opt-in: set each image in a scene for the dress code the day's appointments ask for.
    Off, every image is set in the scene for a day without appointments."""
    scenes: Mapping[str, str] = field(default_factory=lambda: dict(DEFAULT_SCENES))
    prompt_template: str = DEFAULT_PROMPT_TEMPLATE
    """The prompt, with the placeholders of `PROMPT_FIELDS` in braces."""

    def __post_init__(self) -> None:
        endpoint = urllib.parse.urlsplit(self.endpoint)
        local = endpoint.scheme == "http" and endpoint.hostname in LOCAL_HOSTS
        if endpoint.scheme != "https" and not local:
            raise InvalidSettings(
                f"endpoint must be an https URL (http only on this machine), got {self.endpoint!r}"
            )
        if not self.model.strip() or "/" in self.model:
            raise InvalidSettings("model must be an endpoint name such as flux-2-pro")
        if not 1 <= self.max_references <= MAX_INPUT_IMAGES:
            raise InvalidSettings(f"max_references must be 1 to {MAX_INPUT_IMAGES}")
        if self.width % 16 or self.height % 16 or self.width < 64 or self.height < 64:
            raise InvalidSettings("width and height must be multiples of 16, at least 64")
        if self.width * self.height > MAX_PIXELS:
            raise InvalidSettings("FLUX.2 renders at most 4 megapixels")
        if self.model == FLUX_31_IMAGE:
            short, long = sorted((self.width, self.height))
            if short * long < FLUX_31_MIN_PIXELS or short < FLUX_31_MIN_SIDE:
                raise InvalidSettings(
                    f"width and height are too small for {FLUX_31_IMAGE}: at least "
                    f"{FLUX_31_MIN_SIDE} each and {FLUX_31_MIN_PIXELS} pixels in all"
                )
            if long > FLUX_31_MAX_ASPECT * short:
                raise InvalidSettings(
                    f"width and height must be within {FLUX_31_MAX_ASPECT}:1 for {FLUX_31_IMAGE}"
                )
        if not 0 <= self.safety_tolerance <= MAX_SAFETY_TOLERANCE:
            raise InvalidSettings(f"safety_tolerance must be 0 to {MAX_SAFETY_TOLERANCE}")
        if not 64 * 64 <= self.reference_max_pixels <= MAX_PIXELS:
            raise InvalidSettings(f"reference_max_pixels must be {64 * 64} to {MAX_PIXELS}")
        if self.output_format not in MEDIA_TYPES:
            raise InvalidSettings(f"output_format must be one of {sorted(MEDIA_TYPES)}")
        if self.request_timeout_s <= 0:
            raise InvalidSettings("request_timeout_s must be positive")
        if not 1 <= self.render_timeout_min <= MAX_RENDER_TIMEOUT_MIN:
            raise InvalidSettings(f"render_timeout_min must be 1 to {MAX_RENDER_TIMEOUT_MIN}")
        if self.daily_budget_credits < 0:
            raise InvalidSettings("daily_budget_credits must be 0 or more")
        unknown = sorted(self.scenes.keys() - DEFAULT_SCENES.keys())
        if unknown:
            raise InvalidSettings(f"unknown scenes: {', '.join(unknown)}")
        check_prompt_template(self.prompt_template)

    def scene(self, occasion: DressCode | None) -> str:
        """The scene for the day's dress code; a scene the settings leave out keeps its default."""
        if occasion is None or not self.scene_from_appointments:
            return self.scenes.get(NO_APPOINTMENTS) or DEFAULT_SCENES[NO_APPOINTMENTS]
        key = occasion.name.lower()
        return self.scenes.get(key) or DEFAULT_SCENES[key]


@dataclass(frozen=True)
class Reference:
    """An item and, when it got a reference slot, its 1-based image number."""

    item: ClothingItem
    image_number: int | None


class BflFluxImageGenerator:
    """Satisfies `OutfitImageGenerator` with FLUX virtual try-on on the photo of the user, or
    with FLUX.2 or FLUX 3.1, which get the item photos (and the user's, if any) as reference
    images."""

    def __init__(self, api_key: str, settings: BflSettings | None = None) -> None:
        if not api_key:
            raise ValueError("a BFL API key is required")
        self.api_key = api_key
        self.settings = settings or BflSettings()
        self.base_url = self.settings.endpoint.rstrip("/")
        self.opener = urllib.request.build_opener(_KeyGuard(self._may_send_key))

    def start(
        self,
        items: Sequence[tuple[ClothingItem, Image]],
        occasion: DressCode | None = None,
        person: Image | None = None,
    ) -> Submission:
        """Submits the outfit and returns the task's polling URL as the job token, with the
        cost in credits that BFL reports for the task."""
        if not items:
            raise ImageGenerationFailed("an outfit without items cannot be rendered")
        path, payload = self.payload(items, occasion, person)
        submitted = _object(self._post(f"{self.base_url}/v1/{path}", payload), "the submission")
        cost = submitted.get("cost")
        logger.info(
            "BFL task %s: %s credits, %s input MP, %s output MP",
            submitted.get("id"),
            cost,
            submitted.get("input_mp"),
            submitted.get("output_mp"),
        )
        polling_url = submitted.get("polling_url")
        if not isinstance(polling_url, str) or not polling_url:
            raise ImageGenerationFailed("BFL accepted the task but sent no polling_url")
        if not self._may_send_key(polling_url):
            raise ImageGenerationFailed(
                f"BFL sent a polling_url on an unexpected host: {polling_url}"
            )
        return Submission(RenderJob(polling_url), _cost(cost))

    def check(self, job: RenderJob) -> Image | None:
        """Asks once how the task is doing: the image when it is ready, None while it runs or
        when BFL cannot answer right now. Raises `ImageModerated` when BFL refused the request
        or its image as unsafe, and `ImageGenerationFailed` when the task ended without an
        image otherwise or is gone (its result expired), so it must be started again."""
        if not self._may_send_key(job):
            raise ImageGenerationFailed(f"not a BFL polling URL: {job}")
        request = urllib.request.Request(job, headers=self._headers())
        try:
            answer = _object(_json(self._fetch(request, MAX_JSON_BYTES)), "the task")
            if answer.get("status") == READY:
                # the sample stays for ten minutes, so a failed download is tried next time
                return self._download(_sample(answer))
        except _Transient as error:
            logger.info("BFL could not answer for now, checking again later: %s", error)
            return None
        status = answer.get("status")
        if status in MODERATED:
            raise ImageModerated(f"BFL ended the task with {status}{_detail(answer)}")
        if status in FAILED:
            raise ImageGenerationFailed(f"BFL ended the task with {status}{_detail(answer)}")
        return None

    def credits(self) -> float:
        """The account's credit balance. Asking costs nothing, so it is how the key is checked:
        raises `ApiKeyRefused` when BFL refuses the key and `ImageGenerationFailed` when BFL
        cannot answer."""
        request = urllib.request.Request(f"{self.base_url}/v1/credits", headers=self._headers())
        answer = _object(_json(self._fetch(request, MAX_JSON_BYTES)), "the credits")
        balance = answer.get("credits")
        if not isinstance(balance, int | float) or isinstance(balance, bool):
            raise ImageGenerationFailed("BFL sent no credit balance")
        return float(balance)

    def payload(
        self,
        items: Sequence[tuple[ClothingItem, Image]],
        occasion: DressCode | None = None,
        person: Image | None = None,
    ) -> tuple[str, dict[str, object]]:
        """The model's path and its JSON body: the prompt, the photos (shrunk to the pixel
        budget) and the output settings. Where the model takes a seed, it is derived from the
        rest of the body, so the same outfit in the same scene renders the same way again."""
        settings = self.settings
        if person is not None and settings.try_on and not settings.scene_from_appointments:
            return TRY_ON_PATH, self._try_on(items, person)
        return settings.model, self._generation(items, occasion, person)

    def _try_on(
        self, items: Sequence[tuple[ClothingItem, Image]], person: Image
    ) -> dict[str, object]:
        photos = {item.id: photo for item, photo in items}
        garments = in_order([item for item, _ in items])
        body: dict[str, object] = {
            "prompt": build_try_on_prompt(garments),
            "person": self._reference(person),
            "garment": self._reference(*(photos[garment.id] for garment in garments)),
            "output_format": self.settings.output_format,
            "safety_tolerance": self.settings.safety_tolerance,
        }
        body["seed"] = _seed(body)
        return body

    def _generation(
        self,
        items: Sequence[tuple[ClothingItem, Image]],
        occasion: DressCode | None,
        person: Image | None,
    ) -> dict[str, object]:
        """The JSON body for the selected model, with the photos shrunk to the pixel budget."""
        settings = self.settings
        photos = {item.id: photo for item, photo in items}
        first_item = 1 if person is None else 2
        references = assign_references(
            [item for item, _ in items], first_item, settings.max_references
        )
        body: dict[str, object] = {
            "prompt": build_prompt(
                references, settings.scene(occasion), person is not None, settings.prompt_template
            ),
            "width": settings.width,
            "height": settings.height,
            "output_format": settings.output_format,
            "safety_tolerance": settings.safety_tolerance,
        }
        if settings.model == FLUX_31_IMAGE:
            body["safety_tolerance"] = min(settings.safety_tolerance, FLUX_31_MAX_SAFETY_TOLERANCE)
            body["images"] = ([self._reference(person)] if person is not None else []) + [
                self._reference(photos[reference.item.id])
                for reference in references
                if reference.image_number is not None
            ]
        else:
            if not settings.prompt_upsampling:
                body["disable_pup"] = True
            if person is not None:
                body[_input_field(1)] = self._reference(person)
            for reference in references:
                if reference.image_number is not None:
                    photo = photos[reference.item.id]
                    body[_input_field(reference.image_number)] = self._reference(photo)
            body["seed"] = _seed(body)
        return body

    def _reference(self, *photos: Image) -> str:
        """One photo, or several merged on one canvas, within the pixel budget."""
        budget = self.settings.reference_max_pixels
        try:
            return _base64(
                shrink(photos[0], budget) if len(photos) == 1 else collage(photos, budget)
            )
        except UnusablePhoto as error:
            raise ImageGenerationFailed(f"a reference photo {error}") from error

    def _post(self, url: str, payload: dict[str, object]) -> object:
        request = urllib.request.Request(
            url,
            data=json.dumps(payload).encode(),
            headers=self._headers() | {"Content-Type": "application/json"},
            method="POST",
        )
        return _json(self._fetch(request, MAX_JSON_BYTES))

    def _download(self, url: str) -> Image:
        """Fetches the signed sample URL, without the API key: it needs none."""
        scheme = urllib.parse.urlsplit(url).scheme
        if scheme not in ("https", "http"):
            raise ImageGenerationFailed(f"BFL sent a sample that is not a web URL: {url!r}")
        request = urllib.request.Request(url)
        try:
            with urllib.request.urlopen(
                request, timeout=self.settings.request_timeout_s
            ) as response:
                data = _read_limited(response, MAX_IMAGE_BYTES)
                sent_type = response.headers.get_content_type()
        except urllib.error.HTTPError as error:
            message = f"the rendered image could not be downloaded: {error}"
            if error.code == 429 or error.code >= 500:
                raise _Transient(message) from error
            raise ImageGenerationFailed(message) from error
        except (OSError, http.client.HTTPException) as error:
            raise _Transient(f"the rendered image could not be downloaded: {error}") from error
        if data is None:
            raise ImageGenerationFailed(f"the rendered image is over {MAX_IMAGE_BYTES} bytes")
        if not data:
            raise ImageGenerationFailed("the rendered image is empty")
        media_type = (
            sent_type
            if sent_type.startswith("image/")
            else MEDIA_TYPES[self.settings.output_format]
        )
        return Image(data, media_type)

    def _fetch(self, request: urllib.request.Request, limit: int) -> bytes:
        """The body of a BFL API answer. Rate limits, server errors and lost connections raise
        `_Transient`, which `check` takes as "ask again later"; a submission fails on them.
        Redirects are followed through `_KeyGuard`, so the key stays on BFL hosts."""
        try:
            with self.opener.open(request, timeout=self.settings.request_timeout_s) as response:
                body = _read_limited(response, limit)
        except urllib.error.HTTPError as error:
            path = urllib.parse.urlsplit(request.full_url).path
            message = f"BFL answered {error.code}: {_reason(error)} ({path})"
            if error.code == 429 or error.code >= 500:
                raise _Transient(message) from error
            if error.code in (401, 403):
                raise ApiKeyRefused(message) from error
            raise ImageGenerationFailed(message) from error
        except (OSError, http.client.HTTPException) as error:
            raise _Transient(f"BFL is unreachable: {error}") from error
        if body is None:
            raise ImageGenerationFailed(f"BFL sent more than {limit} bytes")
        return body

    def _headers(self) -> dict[str, str]:
        return {"x-key": self.api_key, "Accept": "application/json"}

    def _may_send_key(self, url: str) -> bool:
        """The API key goes only to the configured endpoint or to another BFL host over HTTPS,
        since the global endpoint may hand a task to a regional one."""
        target = urllib.parse.urlsplit(url)
        base = urllib.parse.urlsplit(self.base_url)
        if (target.scheme, target.netloc) == (base.scheme, base.netloc):
            return True
        host = target.hostname or ""
        return target.scheme == "https" and (host == "bfl.ai" or host.endswith(".bfl.ai"))


class _Transient(ImageGenerationFailed):
    """A failure that may pass: a rate limit, a server error or a lost connection."""


class _KeyGuard(urllib.request.HTTPRedirectHandler):
    """Follows a redirect, but without the API key unless the new URL may have it: urllib
    copies every header of the request to the redirect, whatever its host."""

    def __init__(self, may_send_key: Callable[[str], bool]) -> None:
        self.may_send_key = may_send_key

    def redirect_request(  # pyright: ignore[reportIncompatibleMethodOverride]
        self,
        req: urllib.request.Request,
        fp: IO[bytes],
        code: int,
        msg: str,
        headers: http.client.HTTPMessage,
        newurl: str,
    ) -> urllib.request.Request | None:
        redirected = super().redirect_request(req, fp, code, msg, headers, newurl)
        if redirected is not None and not self.may_send_key(redirected.full_url):
            for name in [name for name in redirected.headers if name.lower() == "x-key"]:
                del redirected.headers[name]
        return redirected


def in_order(items: Sequence[ClothingItem]) -> list[ClothingItem]:
    """The items as a prompt names them and their photos follow each other."""
    return sorted(items, key=lambda item: (ORDER.index(item.category), item.id))


def assign_references(
    items: Sequence[ClothingItem], first: int = 1, last: int = MAX_INPUT_IMAGES
) -> list[Reference]:
    """Orders the items as the prompt names them and numbers them as reference images from
    `first` to `last`; any further items (accessories, by the order) are named in text only."""
    return [
        Reference(item, first + position if first + position <= last else None)
        for position, item in enumerate(in_order(items))
    ]


def check_prompt_template(template: str) -> None:
    """Refuses a template that `build_prompt` could not fill: unbalanced braces, a placeholder
    not in `PROMPT_FIELDS` (or with a conversion, format spec, index or attribute), or one
    that leaves out a required placeholder."""
    try:
        parsed = list(string.Formatter().parse(template))
    except ValueError as error:
        raise InvalidSettings(
            f"prompt_template is not a valid template ({error}); write a literal brace twice"
        ) from None
    used: set[str] = set()
    for _, name, spec, conversion in parsed:
        if name is None:
            continue
        if name not in PROMPT_FIELDS or spec or conversion:
            raise InvalidSettings(
                f"prompt_template has an unknown placeholder {{{name}}}; it may use "
                + ", ".join(f"{{{known}}}" for known in PROMPT_FIELDS)
            )
        used.add(name)
    missing = sorted(REQUIRED_PROMPT_FIELDS - used)
    if missing:
        raise InvalidSettings(
            "prompt_template must contain " + ", ".join(f"{{{name}}}" for name in missing)
        )


def build_prompt(
    references: Sequence[Reference],
    scene: str,
    with_person: bool = False,
    template: str = DEFAULT_PROMPT_TEMPLATE,
) -> str:
    """Fills the template, which `check_prompt_template` has accepted."""
    return template.format(
        wearer="The person from image 1" if with_person else "One adult",
        scene=scene,
        items="\n".join(f"- {_describe(reference)}" for reference in references),
        keep_person=(
            "Keep the face, hair and body of the person from image 1. " if with_person else ""
        ),
    )


def build_try_on_prompt(garments: Sequence[ClothingItem]) -> str:
    """The prompt formula of BFL's try-on guide, which asks for a concise description of each
    garment, such as its fit."""
    *others, last = [_garment(garment) for garment in garments]
    named = f"{', '.join(others)} and {last}" if others else last
    return (
        "The person of image 1, maintaining exactly their face and pose, "
        f"wearing the {named} of image 2."
    )


def _garment(item: ClothingItem) -> str:
    description = " ".join(item.details.description.split())
    return f"{item.details.name} ({description})" if description else item.details.name


def _describe(reference: Reference) -> str:
    """The item's category and name; its photo shows the rest."""
    details = reference.item.details
    text = f"{details.category.value}: {details.name}"
    if reference.image_number is not None:
        text += f", exactly as shown in image {reference.image_number}"
    return text


def _seed(body: Mapping[str, object]) -> int:
    """A seed from the request's content, within the range of a signed 32-bit integer."""
    digest = hashlib.sha256(json.dumps(body, sort_keys=True).encode()).digest()
    return int.from_bytes(digest[:4]) & 0x7FFFFFFF


def _base64(image: Image) -> str:
    return base64.b64encode(image.data).decode("ascii")


def _input_field(image_number: int) -> str:
    return "input_image" if image_number == 1 else f"input_image_{image_number}"


def _sample(answer: dict[str, object]) -> str:
    result = _object(answer.get("result"), "the result")
    sample = result.get("sample")
    if not isinstance(sample, str) or not sample:
        raise ImageGenerationFailed("BFL reported the task ready but sent no sample URL")
    return sample


def _cost(cost: object) -> float | None:
    """The task's cost as BFL reports it, or None when it sent no usable number."""
    if isinstance(cost, bool) or not isinstance(cost, int | float) or not math.isfinite(cost):
        return None
    return float(cost)


def _detail(answer: dict[str, object]) -> str:
    for name in ("error", "message", "details"):
        value = answer.get(name)
        if isinstance(value, str) and value:
            return f": {value}"
    return ""


def _json(body: bytes) -> object:
    try:
        return json.loads(body)
    except ValueError as error:
        raise _Transient(f"BFL did not answer in JSON: {error}") from error


def _object(value: object, where: str) -> dict[str, object]:
    if not isinstance(value, dict):
        raise ImageGenerationFailed(f"BFL sent no object for {where}")
    return cast(dict[str, object], value)


def _read_limited(response: IO[bytes], limit: int) -> bytes | None:
    body = response.read(limit + 1)
    return None if len(body) > limit else body


def _reason(error: urllib.error.HTTPError) -> str:
    """BFL explains a refusal in JSON, as `{"message": ...}`, `{"error": ...}` or, for a
    validation error, `{"detail": ...}`. Any other answer is quoted, so the log still shows
    what BFL sent."""
    try:
        text = (_read_limited(error, MAX_JSON_BYTES) or b"").decode(errors="replace")
    except (OSError, http.client.HTTPException):
        text = ""
    try:
        body: object = json.loads(text)
    except ValueError:
        body = None
    if isinstance(body, dict):
        fields = cast(dict[str, object], body)
        for name in ("message", "error", "detail"):
            value = fields.get(name)
            if value:
                return _shortened(_explained(value))
    quoted = " ".join(text.split())
    return _shortened(f"{error.reason}, {quoted or 'without an explanation'}")


def _explained(value: object) -> str:
    """A validation error names each refused field and why, without the `input` it may echo,
    which can be a whole photo."""
    if isinstance(value, str):
        return value
    if isinstance(value, list):
        return "; ".join(_explained(each) for each in cast(list[object], value))
    if isinstance(value, dict):
        fields = cast(dict[str, object], value)
        where, why = fields.get("loc"), fields.get("msg")
        if isinstance(where, list) and isinstance(why, str):
            return f"{'.'.join(str(part) for part in cast(list[object], where))}: {why}"
    return json.dumps(value)


def _shortened(text: str) -> str:
    return text if len(text) <= MAX_REASON_CHARS else f"{text[:MAX_REASON_CHARS]}…"
