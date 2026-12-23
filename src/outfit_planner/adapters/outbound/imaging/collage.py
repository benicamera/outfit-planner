"""Merges item photos into one picture, the garment image of a virtual try-on: BFL's guide asks
for one canvas with every garment on a plain background."""

from __future__ import annotations

import math
from collections.abc import Sequence

import numpy as np
from cv2.typing import MatLike

from outfit_planner.adapters.outbound.imaging.shrink import as_jpeg, scaled_down, upright_pixels
from outfit_planner.application.ports import Image

MARGIN_SHARE = 32
"""The white margin around each photo is this fraction of the largest cell the budget allows."""


def collage(photos: Sequence[Image], max_pixels: int) -> Image:
    """The photos (at least one) in reading order on a white grid of square cells, as a JPEG of
    at most `max_pixels` pixels. No photo is enlarged, so small ones make a smaller canvas.
    Raises `UnusablePhoto`."""
    columns = math.ceil(math.sqrt(len(photos)))
    rows = math.ceil(len(photos) / columns)
    largest_cell = math.isqrt(max_pixels // (columns * rows))
    margin = max(1, largest_cell // MARGIN_SHARE)
    # each photo is scaled before the next is decoded, so only one is in memory at full size
    scaled = [_fitted(photo, largest_cell - 2 * margin) for photo in photos]
    cell = max(max(pixels.shape[:2]) for pixels in scaled) + 2 * margin
    canvas = np.full((rows * cell, columns * cell, 3), 255, dtype=np.uint8)
    for position, pixels in enumerate(scaled):
        row, column = divmod(position, columns)
        height, width = pixels.shape[:2]
        top = row * cell + (cell - height) // 2
        left = column * cell + (cell - width) // 2
        canvas[top : top + height, left : left + width] = pixels
    return as_jpeg(canvas)


def _fitted(photo: Image, side: int) -> MatLike:
    pixels = upright_pixels(photo)
    return scaled_down(pixels, side / max(pixels.shape[:2]))
