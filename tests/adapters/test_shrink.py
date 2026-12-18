import cv2
import numpy as np
import pytest
from cv2.typing import MatLike

from outfit_planner.adapters.outbound.imaging.shrink import shrink
from outfit_planner.application.ports import Image, ImageGenerationFailed

BUDGET = 64 * 64


def encoded(pixels: MatLike, extension: str, media_type: str) -> Image:
    ok, data = cv2.imencode(extension, pixels)
    assert ok
    return Image(data.tobytes(), media_type)


def decoded(image: Image) -> MatLike:
    pixels = cv2.imdecode(np.frombuffer(image.data, np.uint8), cv2.IMREAD_UNCHANGED)
    assert pixels is not None
    return pixels


def test_a_small_jpeg_or_png_goes_as_it_is() -> None:
    pixels = np.full((32, 48, 3), 120, np.uint8)
    for extension, media_type in ((".png", "image/png"), (".jpg", "image/jpeg")):
        image = encoded(pixels, extension, media_type)
        assert shrink(image, BUDGET) is image


def test_a_big_photo_is_scaled_to_the_budget_keeping_its_shape() -> None:
    image = encoded(np.full((400, 300, 3), 120, np.uint8), ".png", "image/png")

    shrunk = shrink(image, BUDGET)

    assert shrunk.media_type == "image/jpeg"
    height, width = decoded(shrunk).shape[:2]
    assert height * width <= BUDGET
    assert abs(height / width - 4 / 3) < 0.05


def test_a_small_photo_of_another_type_becomes_a_jpeg() -> None:
    image = encoded(np.full((16, 16, 3), 120, np.uint8), ".webp", "image/webp")

    shrunk = shrink(image, BUDGET)

    assert shrunk.media_type == "image/jpeg"
    assert decoded(shrunk).shape == (16, 16, 3)


@pytest.mark.parametrize("dtype", [np.uint8, np.uint16])
def test_a_cut_out_is_laid_on_white(dtype: type[np.unsignedinteger]) -> None:
    top = np.iinfo(dtype).max
    pixels = np.zeros((200, 100, 4), dtype)
    pixels[:, :, 2] = top  # red
    pixels[:100, :, 3] = top  # the upper half is opaque, the lower half transparent
    image = encoded(pixels, ".png", "image/png")

    flat = decoded(shrink(image, BUDGET))

    height = flat.shape[0]
    assert list(flat[2, 2]) == pytest.approx([0, 0, 255], abs=8)
    assert list(flat[height - 3, 2]) == pytest.approx([255, 255, 255], abs=8)


def test_bytes_that_are_no_image_fail() -> None:
    with pytest.raises(ImageGenerationFailed, match="not readable"):
        shrink(Image(b"not an image", "image/jpeg"), BUDGET)
