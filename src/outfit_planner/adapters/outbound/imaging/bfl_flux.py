"""Outfit images from the Black Forest Labs API (https://api.bfl.ai), model FLUX.2 [pro].

The API is asynchronous: a POST to the model's endpoint answers `{"id", "polling_url"}`, the
polling URL answers `{"status": "Pending"}` until it answers `{"status": "Ready", "result":
{"sample": <url>}}`, and the sample URL is a signed link that expires after about ten minutes.
So the adapter submits, polls and downloads the image at once; no BFL URL leaves this module.
"""

from __future__ import annotations

import base64
import http.client
import json
import time
import urllib.error
import urllib.parse
import urllib.request
from collections.abc import Callable, Sequence
from dataclasses import dataclass
from typing import IO, cast

from outfit_planner.application.ports import Image, ImageGenerationFailed
from outfit_planner.domain.wardrobe import Category, ClothingItem

GLOBAL_ENDPOINT = "https://api.bfl.ai"
MODEL = "flux-2-pro"
MAX_REFERENCES = 8
"""FLUX.2 [pro] takes `input_image` and `input_image_2` to `input_image_8`."""
MAX_PIXELS = 4 * 1024 * 1024
MAX_JSON_BYTES = 1024 * 1024
MAX_IMAGE_BYTES = 32 * 1024 * 1024
"""A 4 MP PNG is at most about 16 MB, so anything bigger is not the image."""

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


@dataclass(frozen=True)
class Reference:
    """An item and, when it got a reference slot, its 1-based image number."""

    item: ClothingItem
    image_number: int | None


class BflFluxImageGenerator:
    """Satisfies `OutfitImageGenerator` with FLUX.2 [pro], the item photos as references."""

    def __init__(
        self,
        api_key: str,
        base_url: str = GLOBAL_ENDPOINT,
        width: int = 768,
        height: int = 1024,
        output_format: str = "jpeg",
        prompt_upsampling: bool = True,
        timeout_s: float = 120,
        request_timeout_s: float = 30,
        first_poll_s: float = 0.5,
        max_poll_s: float = 5,
        sleep: Callable[[float], None] = time.sleep,
        monotonic: Callable[[], float] = time.monotonic,
    ) -> None:
        if not api_key:
            raise ValueError("a BFL API key is required")
        if width % 16 or height % 16 or width < 64 or height < 64:
            raise ValueError("width and height must be multiples of 16, at least 64")
        if width * height > MAX_PIXELS:
            raise ValueError("FLUX.2 renders at most 4 megapixels")
        if output_format not in MEDIA_TYPES:
            raise ValueError(f"output_format must be one of {sorted(MEDIA_TYPES)}")
        self.api_key = api_key
        self.base_url = base_url.rstrip("/")
        self.width = width
        self.height = height
        self.output_format = output_format
        self.prompt_upsampling = prompt_upsampling
        self.timeout_s = timeout_s
        self.request_timeout_s = request_timeout_s
        self.first_poll_s = first_poll_s
        self.max_poll_s = max_poll_s
        self.sleep = sleep
        self.monotonic = monotonic

    def generate(self, items: Sequence[tuple[ClothingItem, Image]]) -> Image:
        if not items:
            raise ImageGenerationFailed("an outfit without items cannot be rendered")
        payload = self.payload(items)
        submitted = _object(self._post(f"{self.base_url}/v1/{MODEL}", payload), "the submission")
        polling_url = submitted.get("polling_url")
        if not isinstance(polling_url, str) or not polling_url:
            raise ImageGenerationFailed("BFL accepted the task but sent no polling_url")
        sample_url = self._poll(polling_url)
        return self._download(sample_url)

    def payload(self, items: Sequence[tuple[ClothingItem, Image]]) -> dict[str, object]:
        """The JSON body for the model: the prompt, the photos and the output settings."""
        photos = {item.id: photo for item, photo in items}
        references = assign_references([item for item, _ in items])
        body: dict[str, object] = {
            "prompt": build_prompt(references),
            "width": self.width,
            "height": self.height,
            "output_format": self.output_format,
        }
        if not self.prompt_upsampling:
            body["disable_pup"] = True
        for reference in references:
            if reference.image_number is not None:
                field = _input_field(reference.image_number)
                body[field] = base64.b64encode(photos[reference.item.id].data).decode("ascii")
        return body

    def _post(self, url: str, payload: dict[str, object]) -> object:
        request = urllib.request.Request(
            url,
            data=json.dumps(payload).encode(),
            headers=self._headers() | {"Content-Type": "application/json"},
            method="POST",
        )
        return _json(self._fetch(request, MAX_JSON_BYTES))

    def _poll(self, polling_url: str) -> str:
        """Polls until the task is ready and returns its sample URL."""
        if not self._may_send_key(polling_url):
            raise ImageGenerationFailed(
                f"BFL sent a polling_url on an unexpected host: {polling_url}"
            )
        deadline = self.monotonic() + self.timeout_s
        delay = self.first_poll_s
        last = "no answer yet"
        while True:
            try:
                answer = _object(
                    _json(
                        self._fetch(
                            urllib.request.Request(polling_url, headers=self._headers()),
                            MAX_JSON_BYTES,
                        )
                    ),
                    "the task",
                )
            except _Transient as error:
                last = str(error)
            else:
                status = answer.get("status")
                if status == READY:
                    return _sample(answer)
                if status in FAILED:
                    raise ImageGenerationFailed(
                        f"BFL ended the task with {status}{_detail(answer)}"
                    )
                last = f"status {status!r}"
            if self.monotonic() + delay > deadline:
                raise ImageGenerationFailed(
                    f"BFL did not finish within {self.timeout_s} s ({last})"
                )
            self.sleep(delay)
            delay = min(delay * 1.5, self.max_poll_s)

    def _download(self, url: str) -> Image:
        """Fetches the signed sample URL, without the API key: it needs none."""
        scheme = urllib.parse.urlsplit(url).scheme
        if scheme not in ("https", "http"):
            raise ImageGenerationFailed(f"BFL sent a sample that is not a web URL: {url!r}")
        request = urllib.request.Request(url)
        try:
            with urllib.request.urlopen(request, timeout=self.request_timeout_s) as response:
                data = _read_limited(response, MAX_IMAGE_BYTES)
                sent_type = response.headers.get_content_type()
        except (OSError, http.client.HTTPException) as error:
            raise ImageGenerationFailed(
                f"the rendered image could not be downloaded: {error}"
            ) from error
        if data is None:
            raise ImageGenerationFailed(f"the rendered image is over {MAX_IMAGE_BYTES} bytes")
        if not data:
            raise ImageGenerationFailed("the rendered image is empty")
        media_type = (
            sent_type if sent_type.startswith("image/") else MEDIA_TYPES[self.output_format]
        )
        return Image(data, media_type)

    def _fetch(self, request: urllib.request.Request, limit: int) -> bytes:
        """The body of a BFL API answer. Rate limits and server errors raise `_Transient`,
        which polling tolerates; a submission turns every failure into `ImageGenerationFailed`."""
        try:
            with urllib.request.urlopen(request, timeout=self.request_timeout_s) as response:
                body = _read_limited(response, limit)
        except urllib.error.HTTPError as error:
            message = f"BFL answered {error.code}: {_reason(error)}"
            if error.code == 429 or error.code >= 500:
                raise _Transient(message) from error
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


def assign_references(items: Sequence[ClothingItem]) -> list[Reference]:
    """Orders the items as the prompt names them and numbers the first `MAX_REFERENCES` as
    reference images; any further items (accessories, by the order) are described in text."""
    ordered = sorted(items, key=lambda item: (ORDER.index(item.category), item.id))
    return [
        Reference(item, position + 1 if position < MAX_REFERENCES else None)
        for position, item in enumerate(ordered)
    ]


def build_prompt(references: Sequence[Reference]) -> str:
    lines = [
        "A full-body fashion photo of one adult standing in a bright, neutral studio, "
        "facing the camera, head to toe in frame. They wear exactly these clothes and nothing "
        "else that is visible:",
    ]
    for reference in references:
        lines.append(f"- {_describe(reference)}")
    lines.append(
        "Reproduce each referenced garment faithfully: same colour, pattern, cut, material "
        "and details as in its image. Show no other garments, no logos or text, and no "
        "mannequin or hanger."
    )
    return "\n".join(lines)


def _describe(reference: Reference) -> str:
    details = reference.item.details
    text = f"{details.category.value}: {details.name}"
    if details.colors:
        text += f", {', '.join(details.colors)}"
    if details.description.strip():
        text += f" ({details.description.strip()})"
    if reference.image_number is not None:
        text += f", exactly as shown in image {reference.image_number}"
    return text


def _input_field(image_number: int) -> str:
    return "input_image" if image_number == 1 else f"input_image_{image_number}"


def _sample(answer: dict[str, object]) -> str:
    result = _object(answer.get("result"), "the result")
    sample = result.get("sample")
    if not isinstance(sample, str) or not sample:
        raise ImageGenerationFailed("BFL reported the task ready but sent no sample URL")
    return sample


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
    validation error, `{"detail": ...}`."""
    try:
        body: object = json.loads(_read_limited(error, MAX_JSON_BYTES) or b"")
    except (ValueError, OSError):
        return str(error.reason)
    if isinstance(body, dict):
        fields = cast(dict[str, object], body)
        for name in ("message", "error", "detail"):
            value = fields.get(name)
            if isinstance(value, str) and value:
                return value
            if value:
                return json.dumps(value)
    return str(error.reason)
