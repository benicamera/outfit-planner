"""Shrinks reference photos before they go to an image model, with OpenCV.

BFL bills the input megapixels of FLUX.2 requests, and a phone photo is 12 MP or more, so
each reference photo is scaled down to a pixel budget. A photo already within the budget and
already a JPEG or PNG is sent as it is.
"""

from __future__ import annotations

import cv2
import numpy as np
from cv2.typing import MatLike
from numpy.typing import NDArray

from outfit_planner.application.ports import Image, ImageGenerationFailed

SENT_AS_IS = frozenset({"image/jpeg", "image/png"})
# The formats `shrink` can decode (OpenCV's default build). A photo of any other type, such as
# AVIF, HEIC or GIF, would only fail when its outfit is rendered, so it is refused up front.
READABLE = SENT_AS_IS | {"image/webp", "image/bmp", "image/tiff"}
JPEG_QUALITY = 90


def shrink(image: Image, max_pixels: int) -> Image:
    """The photo with at most `max_pixels` pixels, as a JPEG unless it could go as it was.
    Raises `ImageGenerationFailed` when the bytes are no image OpenCV can read."""
    raw = np.frombuffer(image.data, dtype=np.uint8)
    unchanged = cv2.imdecode(raw, cv2.IMREAD_UNCHANGED)
    if unchanged is None or unchanged.size == 0:
        raise ImageGenerationFailed(f"a reference photo ({image.media_type}) is not readable")
    height, width = unchanged.shape[:2]
    if width * height <= max_pixels and image.media_type in SENT_AS_IS:
        return image
    pixels = _flatten(unchanged) if _has_alpha(unchanged) else _oriented(raw)
    scale = min(1.0, (max_pixels / (width * height)) ** 0.5)
    if scale < 1.0:
        height, width = pixels.shape[:2]
        size = (max(1, int(width * scale)), max(1, int(height * scale)))
        pixels = cv2.resize(pixels, size, interpolation=cv2.INTER_AREA)
    ok, encoded = cv2.imencode(".jpg", pixels, [cv2.IMWRITE_JPEG_QUALITY, JPEG_QUALITY])
    if not ok:
        raise ImageGenerationFailed("a reference photo could not be encoded as JPEG")
    return Image(encoded.tobytes(), "image/jpeg")


def _has_alpha(pixels: MatLike) -> bool:
    return pixels.ndim == 3 and pixels.shape[2] == 4


def _oriented(raw: NDArray[np.uint8]) -> MatLike:
    """Decoded as 8-bit colour, turned upright as its EXIF orientation says."""
    pixels = cv2.imdecode(raw, cv2.IMREAD_COLOR)
    if pixels is None:
        raise ImageGenerationFailed("a reference photo is not readable")
    return pixels


def _flatten(pixels: MatLike) -> MatLike:
    """A cut-out with transparency, laid on white: a JPEG has no alpha, and black behind a
    garment would read as part of it."""
    if pixels.dtype == np.uint16:
        pixels = cv2.convertScaleAbs(pixels, alpha=255 / 65535)
    elif pixels.dtype != np.uint8:
        pixels = cv2.convertScaleAbs(pixels, alpha=255)
    blue, green, red, alpha = cv2.split(pixels)
    colour = cv2.merge([blue, green, red])
    opacity = cv2.merge([alpha, alpha, alpha])
    garment = cv2.multiply(colour, opacity, scale=1 / 255)
    background = cv2.bitwise_not(opacity)
    return cv2.add(garment, background)
