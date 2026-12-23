"""Shrinks photos with OpenCV: on intake, and before they go to an image model.

Each photo is decoded when it is added, which refuses anything that is no image, and stored
with at most `STORED_MAX_PIXELS` pixels. BFL bills the input megapixels of FLUX.2 requests, so
each reference photo is scaled down again to the render's pixel budget. A photo already within
the budget and already a JPEG or PNG is kept as it is.
"""

from __future__ import annotations

import cv2
import numpy as np
from cv2.typing import MatLike
from numpy.typing import NDArray

from outfit_planner.adapters.outbound.imaging import MAX_DECODED_PIXELS
from outfit_planner.application.ports import Image

KEPT_AS_IS = {"image/jpeg": b"\xff\xd8\xff", "image/png": b"\x89PNG\r\n\x1a\n"}
"""The types a photo within the budget keeps, each with the bytes its files start with."""
READABLE = frozenset({*KEPT_AS_IS, "image/webp", "image/bmp", "image/tiff"})
"""The types a photo may come in, as the web form's file picker offers them."""
STORED_MAX_PIXELS = 4 * 1024 * 1024
"""The most pixels a stored photo has: the most a render may send (`reference_max_pixels`)."""
JPEG_QUALITY = 90
_KINDS = sorted(kind.removeprefix("image/").upper() for kind in READABLE)
NOT_AN_IMAGE = f"is not a {', '.join(_KINDS[:-1])} or {_KINDS[-1]} image"
TOO_LARGE = f"has more than {MAX_DECODED_PIXELS // 1_000_000} megapixels; save a smaller copy"


class UnusablePhoto(Exception):
    """Bytes that are no image OpenCV reads, or one with more pixels than it may decode. The
    message completes a sentence that names the photo."""


def shrink(image: Image, max_pixels: int) -> Image:
    """The photo with at most `max_pixels` pixels, as a JPEG unless it could stay as it was.
    Raises `UnusablePhoto`."""
    pixels = upright_pixels(image)
    height, width = pixels.shape[:2]
    if width * height <= max_pixels and _kept_as_is(image):
        return image
    return as_jpeg(scaled_down(pixels, (max_pixels / (width * height)) ** 0.5))


def upright_pixels(image: Image) -> MatLike:
    """The photo decoded as 8-bit colour, turned upright as its EXIF orientation says, with
    transparency laid on white. Raises `UnusablePhoto`."""
    raw = np.frombuffer(image.data, dtype=np.uint8)
    unchanged = _decoded(raw, cv2.IMREAD_UNCHANGED)
    if _has_alpha(unchanged):
        return _flatten(unchanged)
    del unchanged  # two decodes of a large photo need not fit in memory together
    return _decoded(raw, cv2.IMREAD_COLOR)


def scaled_down(pixels: MatLike, scale: float) -> MatLike:
    """The pixels with both sides multiplied by `scale`, or as they are from a scale of 1."""
    if scale >= 1.0:
        return pixels
    height, width = pixels.shape[:2]
    size = (max(1, int(width * scale)), max(1, int(height * scale)))
    return cv2.resize(pixels, size, interpolation=cv2.INTER_AREA)


def as_jpeg(pixels: MatLike) -> Image:
    ok, encoded = cv2.imencode(".jpg", pixels, [cv2.IMWRITE_JPEG_QUALITY, JPEG_QUALITY])
    if not ok:
        raise UnusablePhoto("could not be encoded as JPEG")
    return Image(encoded.tobytes(), "image/jpeg")


def _decoded(raw: NDArray[np.uint8], flags: int) -> MatLike:
    """OpenCV raises only when the image is larger than it may decode; bytes it cannot read
    decode to nothing."""
    if raw.size == 0:
        raise UnusablePhoto(NOT_AN_IMAGE)
    try:
        pixels = cv2.imdecode(raw, flags)
    except cv2.error:
        raise UnusablePhoto(TOO_LARGE) from None
    if pixels is None or pixels.size == 0:
        raise UnusablePhoto(NOT_AN_IMAGE)
    return pixels


def _kept_as_is(image: Image) -> bool:
    """A JPEG or PNG, as its media type says and its bytes show."""
    magic = KEPT_AS_IS.get(image.media_type)
    return magic is not None and image.data.startswith(magic)


def _has_alpha(pixels: MatLike) -> bool:
    return pixels.ndim == 3 and pixels.shape[2] == 4


def _flatten(pixels: MatLike) -> MatLike:
    """A cut-out with transparency, laid on white: a JPEG has no alpha, and black behind a
    garment would read as part of it. Computed in place, as a cut-out can be large."""
    if pixels.dtype == np.uint16:
        pixels = cv2.convertScaleAbs(pixels, alpha=255 / 65535)
    elif pixels.dtype != np.uint8:
        pixels = cv2.convertScaleAbs(pixels, alpha=255)
    colour = cv2.cvtColor(pixels, cv2.COLOR_BGRA2BGR)
    opacity = cv2.cvtColor(cv2.extractChannel(pixels, 3), cv2.COLOR_GRAY2BGR)
    cv2.multiply(colour, opacity, dst=colour, scale=1 / 255)
    cv2.bitwise_not(opacity, dst=opacity)
    return cv2.add(colour, opacity, dst=colour)
