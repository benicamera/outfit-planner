import base64
import hashlib
import struct
from collections.abc import Iterator

import cv2
import numpy as np
import pytest
from cv2.typing import MatLike

from outfit_planner.adapters.outbound.imaging.bfl_flux import (
    DEFAULT_SCENES,
    MAX_INPUT_IMAGES,
    BflFluxImageGenerator,
    BflSettings,
    assign_references,
    build_prompt,
)
from outfit_planner.application.ports import (
    ApiKeyRefused,
    Image,
    ImageGenerationFailed,
    ImageModerated,
    RenderJob,
)
from outfit_planner.domain.errors import InvalidSettings
from outfit_planner.domain.wardrobe import Category, ClothingItem, DressCode, ItemDetails
from tests.adapters.fake_bfl import (
    API_KEY,
    JPEG,
    FakeBfl,
    Reply,
    redirect,
    reply,
    running,
)
from tests.adapters.fake_bfl import TASK_ID as TASK
from tests.builders import EVERY_CODE, item


@pytest.fixture(autouse=True)
def no_proxy(monkeypatch: pytest.MonkeyPatch) -> None:
    """The fake API is local, so a proxy set in the environment must not see it."""
    monkeypatch.setenv("no_proxy", "*")


@pytest.fixture
def bfl() -> Iterator[FakeBfl]:
    with running() as fake:
        yield fake


def generator(bfl: FakeBfl, **options: object) -> BflFluxImageGenerator:
    settings = BflSettings(endpoint=bfl.base_url, **options)  # type: ignore[arg-type]
    return BflFluxImageGenerator(API_KEY, settings)


def render(
    flux: BflFluxImageGenerator,
    items: list[tuple[ClothingItem, Image]],
    occasion: DressCode | None = None,
    person: Image | None = None,
    checks: int = 20,
) -> Image:
    """Starts the render and checks it as a scheduler would, at most `checks` times."""
    job = flux.start(items, occasion, person).job
    for _ in range(checks):
        image = flux.check(job)
        if image is not None:
            return image
    raise AssertionError(f"no image after {checks} checks")


def photo(name: str) -> Image:
    """A small PNG with a colour of its own, so each photo's bytes differ."""
    colour = list(hashlib.sha256(name.encode()).digest()[:3])
    pixels = np.full((8, 8, 3), colour, dtype=np.uint8)
    ok, encoded = cv2.imencode(".png", pixels)
    assert ok
    return Image(encoded.tobytes(), "image/png")


def sent(name: str) -> str:
    """The photo as the request carries it: small enough to go unchanged."""
    return base64.b64encode(photo(name).data).decode()


def described(item_id: str, category: Category, **fields: object) -> ClothingItem:
    plain = item(item_id, category)
    return ClothingItem(
        plain.id,
        ItemDetails(item_id.replace("-", " "), category, 3, EVERY_CODE, **fields),  # type: ignore[arg-type]
        plain.photo,
    )


def outfit() -> list[tuple[ClothingItem, Image]]:
    items = [
        described("white-sneakers", Category.SHOES, colors=("white",)),
        described("blue-jeans", Category.BOTTOM, colors=("blue",), description="slim fit"),
        described("grey-sweater", Category.TOP, colors=("grey",)),
    ]
    return [(clothing, photo(clothing.id)) for clothing in items]


def test_renders_an_outfit_from_its_photos(bfl: FakeBfl) -> None:
    image = render(generator(bfl), outfit())

    assert image == Image(JPEG, "image/jpeg")
    assert bfl.submit_paths == ["/v1/flux-2-pro"]
    [body] = bfl.submitted
    assert body["width"] == 768
    assert body["height"] == 1024
    assert body["output_format"] == "jpeg"
    assert body["input_image"] == sent("grey-sweater")
    assert body["input_image_2"] == sent("blue-jeans")
    assert body["input_image_3"] == sent("white-sneakers")
    assert "input_image_4" not in body
    assert body["disable_pup"] is True
    prompt = body["prompt"]
    assert isinstance(prompt, str)
    assert "One adult stands in a bright, neutral photo studio" in prompt
    assert "- top: grey sweater, exactly as shown in image 1\n" in prompt
    assert "- bottom: blue jeans, exactly as shown in image 2\n" in prompt
    assert "- shoes: white sneakers, exactly as shown in image 3\n" in prompt
    assert "slim fit" not in prompt
    assert "blue," not in prompt


def test_the_user_is_image_1_and_the_items_follow(bfl: FakeBfl) -> None:
    me = photo("me")

    render(generator(bfl, try_on=False), outfit(), person=me)

    [body] = bfl.submitted
    assert body["input_image"] == sent("me")
    assert body["input_image_2"] == sent("grey-sweater")
    assert body["input_image_4"] == sent("white-sneakers")
    prompt = body["prompt"]
    assert isinstance(prompt, str)
    assert "The person from image 1 stands" in prompt
    assert "- top: grey sweater, exactly as shown in image 2\n" in prompt
    assert "Keep the face, hair and body of the person from image 1." in prompt


@pytest.mark.parametrize("code", list(DressCode))
def test_opted_in_the_scene_follows_the_days_dress_code(bfl: FakeBfl, code: DressCode) -> None:
    render(generator(bfl, scene_from_appointments=True), outfit(), occasion=code)

    prompt = bfl.submitted[0]["prompt"]
    assert isinstance(prompt, str)
    assert f"stands {DEFAULT_SCENES[code.name.lower()]}, facing" in prompt


def test_a_scene_from_the_settings_replaces_its_default(bfl: FakeBfl) -> None:
    scenes = {"business": "in a glass meeting room"}

    flux = generator(bfl, scenes=scenes, scene_from_appointments=True)
    render(flux, outfit(), occasion=DressCode.BUSINESS)
    render(flux, outfit(), occasion=DressCode.FORMAL)

    first, second = (body["prompt"] for body in bfl.submitted)
    assert isinstance(first, str) and isinstance(second, str)
    assert "stands in a glass meeting room," in first
    assert f"stands {DEFAULT_SCENES['formal']}," in second


def test_by_default_every_image_is_set_in_the_neutral_scene(bfl: FakeBfl) -> None:
    render(generator(bfl), outfit(), occasion=DressCode.FORMAL)

    prompt = bfl.submitted[0]["prompt"]
    assert isinstance(prompt, str)
    assert f"stands {DEFAULT_SCENES['none']}, facing" in prompt


def test_the_default_template_gives_the_full_prompt() -> None:
    references = assign_references([described("dress", Category.ONE_PIECE)], first=2)

    assert build_prompt(references, "in a studio", with_person=True) == (
        "A full-body fashion photo. The person from image 1 stands in a studio, facing the "
        "camera, head to toe in frame, wearing exactly these clothes and nothing else that is "
        "visible:\n"
        "- one-piece: dress, exactly as shown in image 2\n"
        "Keep the face, hair and body of the person from image 1. Reproduce each referenced "
        "garment faithfully: same colour, pattern, cut, material and details as in its image. "
        "Show no other garments, no logos or text, and no mannequin or hanger."
    )


def test_a_prompt_template_from_the_settings_replaces_the_default(bfl: FakeBfl) -> None:
    template = "Editorial shot {{film}}: {wearer} {scene}.\n{items}\n{keep_person}No text."

    flux = generator(bfl, prompt_template=template, try_on=False)
    render(flux, outfit(), person=photo("me"))

    assert bfl.submitted[0]["prompt"] == (
        f"Editorial shot {{film}}: The person from image 1 {DEFAULT_SCENES['none']}.\n"
        "- top: grey sweater, exactly as shown in image 2\n"
        "- bottom: blue jeans, exactly as shown in image 3\n"
        "- shoes: white sneakers, exactly as shown in image 4\n"
        "Keep the face, hair and body of the person from image 1. No text."
    )


def test_the_model_and_size_come_from_the_settings(bfl: FakeBfl) -> None:
    render(generator(bfl, model="flux-2-max", width=1024, height=1024), outfit())

    assert bfl.submit_paths == ["/v1/flux-2-max"]
    assert (bfl.submitted[0]["width"], bfl.submitted[0]["height"]) == (1024, 1024)


def test_flux_31_sends_references_in_the_images_array(bfl: FakeBfl) -> None:
    generator(bfl, model="flux-3.1-image").start(outfit())

    assert bfl.submit_paths == ["/v1/flux-3.1-image"]
    [body] = bfl.submitted
    assert body["images"] == [
        sent("grey-sweater"),
        sent("blue-jeans"),
        sent("white-sneakers"),
    ]
    assert body["width"] == 768
    assert body["height"] == 1024
    assert body["output_format"] == "jpeg"
    assert "input_image" not in body
    assert "disable_pup" not in body
    assert "seed" not in body


@pytest.mark.parametrize(("model", "sent_tolerance"), [("flux-3.1-image", 4), ("flux-2-pro", 5)])
def test_flux_31_gets_no_safety_tolerance_above_its_limit(
    bfl: FakeBfl, model: str, sent_tolerance: int
) -> None:
    generator(bfl, model=model, safety_tolerance=5).start(outfit())

    assert bfl.submitted[0]["safety_tolerance"] == sent_tolerance


def test_flux_31_puts_the_users_photo_first_in_the_images_array(bfl: FakeBfl) -> None:
    generator(bfl, model="flux-3.1-image", try_on=False).start(outfit(), person=photo("me"))

    assert bfl.submitted[0]["images"] == [
        sent("me"),
        sent("grey-sweater"),
        sent("blue-jeans"),
        sent("white-sneakers"),
    ]


def test_start_submits_and_returns_without_polling(bfl: FakeBfl) -> None:
    job = generator(bfl).start(outfit()).job

    assert job == f"{bfl.base_url}/v1/get_result?id={TASK}"
    assert len(bfl.submitted) == 1
    assert bfl.polls == 0


def test_each_check_asks_once_with_the_key_and_downloads_without_it(bfl: FakeBfl) -> None:
    bfl.statuses = ["Pending", "Reasoning", "Generating", "Ready"]
    flux = generator(bfl)
    job = flux.start(outfit()).job

    answers = [flux.check(job) for _ in range(4)]

    assert answers[:3] == [None, None, None]
    assert answers[3] == Image(JPEG, "image/jpeg")
    assert bfl.polls == 4
    assert bfl.poll_keys == [API_KEY] * 4
    assert bfl.download_keys == [None]


def test_a_check_of_a_job_that_is_not_a_bfl_url_sends_nothing(bfl: FakeBfl) -> None:
    with pytest.raises(ImageGenerationFailed, match="not a BFL polling URL"):
        generator(bfl).check(RenderJob("https://attacker.example/steal"))

    assert bfl.polls == 0


@pytest.mark.parametrize(
    "status",
    [
        "Error",
        "Request Moderated",
        "Content Moderated",
        "Task not found",
        "No Card Generated",
        "Failed",
    ],
)
def test_a_task_that_ends_without_an_image_fails(bfl: FakeBfl, status: str) -> None:
    bfl.statuses = ["Pending", status]

    with pytest.raises(ImageGenerationFailed, match=status):
        render(generator(bfl), outfit())

    assert bfl.download_keys == []


@pytest.mark.parametrize("status", ["Request Moderated", "Content Moderated"])
def test_a_moderated_task_says_so(bfl: FakeBfl, status: str) -> None:
    bfl.statuses = [status]

    with pytest.raises(ImageModerated, match=status):
        render(generator(bfl), outfit())


@pytest.mark.parametrize("status", ["Error", "Task not found", "No Card Generated", "Failed"])
def test_a_task_that_fails_otherwise_is_not_moderated(bfl: FakeBfl, status: str) -> None:
    bfl.statuses = [status]

    with pytest.raises(ImageGenerationFailed) as failure:
        render(generator(bfl), outfit())

    assert not isinstance(failure.value, ImageModerated)


def test_a_failed_task_reports_bfls_reason(bfl: FakeBfl) -> None:
    bfl.statuses = ["Error"]
    bfl.poll_extra = {"error": "invalid_image"}

    with pytest.raises(ImageGenerationFailed, match="Error: invalid_image"):
        render(generator(bfl), outfit())


def test_an_unknown_status_is_polled_again(bfl: FakeBfl) -> None:
    bfl.statuses = ["Queued", "Ready"]

    assert render(generator(bfl), outfit()).data == JPEG


@pytest.mark.parametrize(
    ("status", "body", "reason"),
    [
        (402, {"message": "Your account does not have enough credits"}, "402: Your account"),
        (403, {"detail": "Forbidden"}, "403: Forbidden"),
        (
            422,
            {"detail": [{"loc": ["body", "width"], "msg": "bad"}]},
            r"422: body\.width: bad \(/v1/flux-2-pro\)$",
        ),
        (422, {"errors": ["images: too many"]}, "422: .*images: too many"),
        (422, {"detail": []}, "422: Unprocessable .*detail"),
        (429, {"message": "Too many concurrent requests"}, "429: Too many"),
        (500, {"message": "boom"}, "500: boom"),
    ],
)
def test_a_refused_submission_fails_with_the_reason(
    bfl: FakeBfl, status: int, body: object, reason: str
) -> None:
    bfl.submit_reply = reply(status, body)

    with pytest.raises(ImageGenerationFailed, match=reason):
        render(generator(bfl), outfit())

    assert bfl.polls == 0


def test_a_refusal_that_is_no_json_is_quoted(bfl: FakeBfl) -> None:
    bfl.submit_reply = Reply(422, b"images[0] is not\n valid", "text/plain")

    with pytest.raises(ImageGenerationFailed, match=r"422: .*images\[0\] is not valid"):
        generator(bfl).start(outfit())


def test_a_refusal_does_not_repeat_the_photo_it_refuses(bfl: FakeBfl) -> None:
    refused = {"loc": ["body", "images", 0], "msg": "not an image", "input": "QUJD" * 9000}
    bfl.submit_reply = reply(422, {"detail": [refused]})

    with pytest.raises(ImageGenerationFailed, match=r"body\.images\.0: not an image") as failure:
        generator(bfl).start(outfit())

    assert "QUJD" not in str(failure.value)


def test_a_wrong_key_fails(bfl: FakeBfl) -> None:
    wrong = BflFluxImageGenerator("bfl_wrong", BflSettings(endpoint=bfl.base_url))

    with pytest.raises(ApiKeyRefused, match="401: Not authenticated"):
        render(wrong, outfit())


def test_the_credit_balance_is_read_without_spending_any(bfl: FakeBfl) -> None:
    assert generator(bfl).credits() == 1234.5
    assert bfl.submitted == []


def test_a_wrong_key_is_refused_when_reading_the_credits(bfl: FakeBfl) -> None:
    wrong = BflFluxImageGenerator("bfl_wrong", BflSettings(endpoint=bfl.base_url))

    with pytest.raises(ApiKeyRefused, match="403: Not authenticated"):
        wrong.credits()


@pytest.mark.parametrize(
    "answer",
    [reply(503, {"detail": "Service Unavailable"}), reply(200, {"balance": 3})],
)
def test_credits_bfl_cannot_tell_fail_without_blaming_the_key(bfl: FakeBfl, answer: Reply) -> None:
    bfl.credits_reply = answer

    with pytest.raises(ImageGenerationFailed) as raised:
        generator(bfl).credits()

    assert not isinstance(raised.value, ApiKeyRefused)


def test_a_submission_without_a_polling_url_fails(bfl: FakeBfl) -> None:
    bfl.submit_reply = reply(200, {"id": "task-123"})

    with pytest.raises(ImageGenerationFailed, match="polling_url"):
        render(generator(bfl), outfit())


def test_rate_limits_server_errors_and_lost_answers_mean_check_again_later(
    bfl: FakeBfl,
) -> None:
    bfl.poll_replies = [
        reply(429, {"message": "slow down"}, **{"Retry-After": "7"}),
        reply(503, {"message": "busy"}),
        Reply(200, b"<html>Bad Gateway</html>"),
    ]
    flux = generator(bfl)
    job = flux.start(outfit()).job

    assert [flux.check(job) for _ in range(3)] == [None, None, None]
    assert render(flux, outfit()).data == JPEG


def test_a_client_error_while_polling_fails_at_once(bfl: FakeBfl) -> None:
    bfl.poll_replies = [reply(401, {"detail": "Not authenticated"})]

    with pytest.raises(ImageGenerationFailed, match="401"):
        render(generator(bfl), outfit())

    assert bfl.polls == 1


def test_the_key_is_not_sent_to_a_foreign_polling_url(bfl: FakeBfl) -> None:
    bfl.polling_url = "https://attacker.example/v1/get_result?id=task-123"

    with pytest.raises(ImageGenerationFailed, match="unexpected host"):
        render(generator(bfl), outfit())


def test_a_ready_task_without_a_sample_fails(bfl: FakeBfl) -> None:
    bfl.statuses = ["Ready"]
    bfl.sample_url = ""

    with pytest.raises(ImageGenerationFailed, match="no sample"):
        render(generator(bfl), outfit())


def test_a_sample_that_is_not_a_web_url_fails(bfl: FakeBfl) -> None:
    bfl.sample_url = "file:///etc/passwd"

    with pytest.raises(ImageGenerationFailed, match="not a web URL"):
        render(generator(bfl), outfit())


def test_an_expired_sample_fails(bfl: FakeBfl) -> None:
    bfl.sample_url = f"{bfl.base_url}/expired/sample.jpeg"

    with pytest.raises(ImageGenerationFailed, match="could not be downloaded"):
        render(generator(bfl), outfit())


def test_a_download_that_fails_for_now_is_tried_at_the_next_check(bfl: FakeBfl) -> None:
    bfl.statuses = ["Ready"]
    bfl.download_replies = [reply(503, {"detail": "busy"})]
    flux = generator(bfl)
    job = flux.start(outfit()).job

    assert flux.check(job) is None
    assert flux.check(job) == Image(JPEG, "image/jpeg")
    assert len(bfl.download_keys) == 2


def test_png_output_is_asked_for_and_typed(bfl: FakeBfl) -> None:
    bfl.image = b"\x89PNG fake"
    bfl.image_type = "application/octet-stream"

    image = render(generator(bfl, output_format="png"), outfit())

    assert bfl.submitted[0]["output_format"] == "png"
    assert image == Image(b"\x89PNG fake", "image/png")


def test_an_empty_outfit_is_not_submitted(bfl: FakeBfl) -> None:
    with pytest.raises(ImageGenerationFailed):
        render(generator(bfl), [])

    assert bfl.submitted == []


def test_accessories_past_the_reference_limit_are_named_in_text_only() -> None:
    accessories = [described(f"ring-{n}", Category.ACCESSORY) for n in range(MAX_INPUT_IMAGES)]
    base = [described("dress", Category.ONE_PIECE), described("boots", Category.SHOES)]

    references = assign_references(accessories + base)

    numbered = [r for r in references if r.image_number is not None]
    assert [r.image_number for r in numbered] == list(range(1, MAX_INPUT_IMAGES + 1))
    assert [r.item.id for r in numbered[:2]] == ["dress", "boots"]
    left_out = [r.item.id for r in references if r.image_number is None]
    assert left_out == ["ring-6", "ring-7"]
    prompt = build_prompt(references, "in a studio")
    assert "accessory: ring 7\n" in prompt


def test_the_users_photo_takes_a_reference_slot_from_the_items() -> None:
    accessories = [described(f"ring-{n}", Category.ACCESSORY) for n in range(MAX_INPUT_IMAGES)]

    references = assign_references(accessories, first=2, last=5)

    assert [r.image_number for r in references] == [2, 3, 4, 5, None, None, None, None]


@pytest.mark.parametrize(
    "options",
    [
        {"width": 770},
        {"height": 32},
        {"model": "flux-3.1-image", "width": 400, "height": 400},
        {"model": "flux-3.1-image", "width": 176, "height": 1408},
        {"model": "flux-3.1-image", "width": 192, "height": 1600},
        {"width": 4096, "height": 4096},
        {"output_format": "webp"},
        {"endpoint": "ftp://api.bfl.ai"},
        {"model": "../v2/other"},
        {"max_references": 9},
        {"max_references": 0},
        {"request_timeout_s": 0},
        {"endpoint": "http://api.bfl.ai"},
        {"safety_tolerance": 6},
        {"safety_tolerance": -1},
        {"reference_max_pixels": 100},
        {"scenes": {"party": "on a dance floor"}},
        {"prompt_template": "A photo {wearer} {scene}"},
        {"prompt_template": "{items} {colour}"},
        {"prompt_template": "{items} {}"},
        {"prompt_template": "{items} {scene!r}"},
        {"prompt_template": "{items} {scene:>40}"},
        {"prompt_template": "{items} {scene.upper}"},
        {"prompt_template": "{items} {scene[0]}"},
        {"prompt_template": "{items} {scene"},
        {"prompt_template": "{items} }"},
    ],
)
def test_impossible_settings_are_refused(options: dict[str, object]) -> None:
    with pytest.raises(InvalidSettings):
        BflSettings(**options)  # type: ignore[arg-type]


def test_a_key_is_required() -> None:
    with pytest.raises(ValueError):
        BflFluxImageGenerator("")


def test_prompt_upsampling_can_be_turned_on(bfl: FakeBfl) -> None:
    render(generator(bfl, prompt_upsampling=True), outfit())

    assert "disable_pup" not in bfl.submitted[0]


def test_big_photos_are_shrunk_before_they_are_sent(bfl: FakeBfl) -> None:
    big = np.full((2000, 1500, 3), 90, np.uint8)
    ok, data = cv2.imencode(".jpg", big)
    assert ok
    items = [(clothing, Image(data.tobytes(), "image/jpeg")) for clothing, _ in outfit()]

    render(generator(bfl, reference_max_pixels=256 * 256), items)

    sent_photo = base64.b64decode(str(bfl.submitted[0]["input_image"]))
    pixels = cv2.imdecode(np.frombuffer(sent_photo, np.uint8), cv2.IMREAD_COLOR)
    assert pixels is not None
    assert pixels.shape[0] * pixels.shape[1] <= 256 * 256


def test_a_photo_that_is_no_image_is_not_submitted(bfl: FakeBfl) -> None:
    items = [(clothing, Image(b"not an image", "image/jpeg")) for clothing, _ in outfit()]

    with pytest.raises(ImageGenerationFailed, match="reference photo is not a"):
        render(generator(bfl), items)

    assert bfl.submitted == []


def test_the_safety_tolerance_and_a_content_seed_are_sent(bfl: FakeBfl) -> None:
    flux = generator(bfl, safety_tolerance=4, scene_from_appointments=True)
    render(flux, outfit())
    render(flux, outfit())
    render(flux, outfit(), occasion=DressCode.FORMAL)

    first, again, formal = bfl.submitted
    assert first["safety_tolerance"] == 4
    assert isinstance(first["seed"], int) and 0 <= first["seed"] < 2**31
    assert again["seed"] == first["seed"]
    assert formal["seed"] != first["seed"]


def test_a_redirect_to_another_host_does_not_get_the_key(bfl: FakeBfl) -> None:
    other_host = bfl.base_url.replace("127.0.0.1", "localhost")
    bfl.poll_replies = [redirect(f"{other_host}/elsewhere/{TASK}")]

    assert render(generator(bfl), outfit()).data == JPEG
    assert bfl.elsewhere_keys == [None]


def test_a_redirect_on_the_api_host_keeps_the_key(bfl: FakeBfl) -> None:
    bfl.poll_replies = [redirect(f"{bfl.base_url}/elsewhere/{TASK}")]

    assert render(generator(bfl), outfit()).data == JPEG
    assert bfl.elsewhere_keys == [API_KEY]


def test_the_cost_of_a_task_is_logged(bfl: FakeBfl, caplog: pytest.LogCaptureFixture) -> None:
    bfl.submit_extra = {"cost": 4.5, "input_mp": 3.1, "output_mp": 0.79}

    with caplog.at_level("INFO"):
        render(generator(bfl), outfit())

    assert "4.5 credits, 3.1 input MP, 0.79 output MP" in caplog.text


@pytest.mark.parametrize(
    ("extra", "credits"),
    [({"cost": 4.5}, 4.5), ({"cost": 9}, 9.0), ({}, None), ({"cost": "4.5"}, None)],
)
def test_start_reports_the_cost_bfl_bills(
    bfl: FakeBfl, extra: dict[str, object], credits: float | None
) -> None:
    bfl.submit_extra = extra

    assert generator(bfl).start(outfit()).credits == credits


RED, GREEN, BLUE = (0, 0, 255), (0, 255, 0), (255, 0, 0)
"""As OpenCV orders the channels: blue, green, red."""


def solid(colour: tuple[int, int, int], height: int = 64, width: int = 64) -> MatLike:
    return np.full((height, width, 3), colour, np.uint8)


def encoded(pixels: MatLike, extension: str = ".png") -> Image:
    ok, data = cv2.imencode(extension, pixels)
    assert ok
    return Image(data.tobytes(), "image/png" if extension == ".png" else "image/jpeg")


def turned_right(photo: Image) -> Image:
    """A JPEG that says in its EXIF data to be shown turned a quarter to the right."""
    orientation = struct.pack("<2sHIHHHIII", b"II", 42, 8, 1, 0x0112, 3, 1, 6, 0)
    exif = b"Exif\0\0" + orientation
    segment = b"\xff\xe1" + struct.pack(">H", len(exif) + 2) + exif
    return Image(photo.data[:2] + segment + photo.data[2:], photo.media_type)


def garments(top: Image, bottom: Image, shoes: Image) -> list[tuple[ClothingItem, Image]]:
    """Out of order, so a test sees the order the adapter gives them."""
    return [
        (described("boots", Category.SHOES), shoes),
        (described("tee", Category.TOP), top),
        (described("jeans", Category.BOTTOM), bottom),
    ]


def sent_canvas(bfl: FakeBfl) -> MatLike:
    [body] = bfl.submitted
    data = base64.b64decode(str(body["garment"]))
    assert data.startswith(b"\xff\xd8\xff")
    pixels = cv2.imdecode(np.frombuffer(data, np.uint8), cv2.IMREAD_COLOR)
    assert pixels is not None
    return pixels


def box(canvas: MatLike, colour: tuple[int, int, int]) -> tuple[int, int, int, int]:
    """Where the colour lies on the canvas: top, left, height and width."""
    near = np.abs(canvas.astype(int) - np.array(colour)).max(axis=2) < 60
    rows, columns = np.nonzero(near)
    assert rows.size, f"{colour} is not on the canvas"
    top, left = int(rows.min()), int(columns.min())
    return top, left, int(rows.max()) - top + 1, int(columns.max()) - left + 1


def test_with_a_photo_of_the_user_the_outfit_is_tried_on(bfl: FakeBfl) -> None:
    image = render(generator(bfl, safety_tolerance=4), outfit(), person=photo("me"))

    assert image == Image(JPEG, "image/jpeg")
    assert bfl.submit_paths == ["/v1/flux-tools/vto-v2"]
    [body] = bfl.submitted
    assert body.keys() == {
        "prompt",
        "person",
        "garment",
        "output_format",
        "safety_tolerance",
        "seed",
    }
    assert body["person"] == sent("me")
    assert body["output_format"] == "jpeg"
    assert body["safety_tolerance"] == 4
    assert body["prompt"] == (
        "The person of image 1, maintaining exactly their face and pose, wearing the "
        "grey sweater, blue jeans (slim fit) and white sneakers of image 2."
    )


def test_a_try_on_repeats_its_seed_for_the_same_outfit_only(bfl: FakeBfl) -> None:
    flux = generator(bfl)
    render(flux, outfit(), person=photo("me"))
    render(flux, outfit(), person=photo("me"), occasion=DressCode.FORMAL)
    render(flux, outfit()[:2], person=photo("me"))

    first, again, other = (body["seed"] for body in bfl.submitted)
    assert isinstance(first, int) and 0 <= first < 2**31
    assert again == first
    assert other != first


def test_a_single_item_is_tried_on_from_its_own_photo(bfl: FakeBfl) -> None:
    dress = described("dress", Category.ONE_PIECE, description="ankle-length,\n  loose  fit\n")

    render(generator(bfl), [(dress, photo("dress"))], person=photo("me"))

    [body] = bfl.submitted
    assert body["garment"] == sent("dress")
    assert body["prompt"] == (
        "The person of image 1, maintaining exactly their face and pose, wearing the "
        "dress (ankle-length, loose fit) of image 2."
    )


def test_the_garments_lie_apart_on_a_white_canvas_in_the_prompts_order(bfl: FakeBfl) -> None:
    items = garments(encoded(solid(RED)), encoded(solid(GREEN)), encoded(solid(BLUE)))

    render(generator(bfl), items, person=photo("me"))

    canvas = sent_canvas(bfl)
    top, bottom, shoes = (box(canvas, colour) for colour in (RED, GREEN, BLUE))
    assert bottom[0] == pytest.approx(top[0], abs=2)
    assert bottom[1] > top[1] + top[3] + 2
    assert shoes[1] == pytest.approx(top[1], abs=2)
    assert shoes[0] > top[0] + top[2] + 2
    corners = [canvas[y, x] for y in (0, -1) for x in (0, -1)]
    assert np.min(corners) > 245


def test_small_garment_photos_are_not_enlarged(bfl: FakeBfl) -> None:
    items = garments(encoded(solid(RED)), encoded(solid(GREEN)), encoded(solid(BLUE)))

    render(generator(bfl), items, person=photo("me"))

    canvas = sent_canvas(bfl)
    assert box(canvas, RED)[2:] == pytest.approx((64, 64), abs=4)
    assert max(canvas.shape[:2]) < 256


def test_big_photos_are_shrunk_for_a_try_on(bfl: FakeBfl) -> None:
    red, green, blue = (encoded(solid(c, 2000, 1000), ".jpg") for c in (RED, GREEN, BLUE))
    budget = 256 * 256

    flux = generator(bfl, reference_max_pixels=budget)
    render(flux, garments(red, green, blue), person=red)

    canvas = sent_canvas(bfl)
    assert budget * 0.9 < canvas.shape[0] * canvas.shape[1] <= budget
    for colour in (RED, GREEN, BLUE):
        _, _, height, width = box(canvas, colour)
        assert height / width == pytest.approx(2, abs=0.1)
    person = base64.b64decode(str(bfl.submitted[0]["person"]))
    pixels = cv2.imdecode(np.frombuffer(person, np.uint8), cv2.IMREAD_COLOR)
    assert pixels is not None
    assert budget * 0.9 < pixels.shape[0] * pixels.shape[1] <= budget


def test_a_cut_out_lies_on_white_on_the_canvas(bfl: FakeBfl) -> None:
    cut_out = np.zeros((64, 64, 4), np.uint8)
    cut_out[:32] = (*RED, 255)  # the lower half is transparent black
    items = garments(encoded(cut_out), encoded(solid(GREEN)), encoded(solid(BLUE)))

    render(generator(bfl), items, person=photo("me"))

    canvas = sent_canvas(bfl)
    top, left, height, width = box(canvas, RED)
    assert (height, width) == pytest.approx((32, 64), abs=4)
    transparent_half = canvas[top + height + 8 : top + 60, left + 8 : left + 56]
    assert transparent_half.min() > 245


def test_a_photo_turned_by_its_exif_data_is_upright_on_the_canvas(bfl: FakeBfl) -> None:
    lying = turned_right(encoded(solid(RED, height=32, width=64), ".jpg"))
    items = garments(lying, encoded(solid(GREEN)), encoded(solid(BLUE)))

    render(generator(bfl), items, person=photo("me"))

    assert box(sent_canvas(bfl), RED)[2:] == pytest.approx((64, 32), abs=4)


def test_every_item_is_on_the_canvas_however_many_there_are(bfl: FakeBfl) -> None:
    colours = [
        (blue, green, red) for blue in (0, 128, 255) for green in (0, 128, 255) for red in (0, 255)
    ][: MAX_INPUT_IMAGES + 2]
    items = [
        (described(f"ring-{n:02}", Category.ACCESSORY), encoded(solid(colour)))
        for n, colour in enumerate(colours)
    ]

    render(generator(bfl, max_references=2), items, person=photo("me"))

    canvas = sent_canvas(bfl)
    cell = canvas.shape[1] // 4
    assert canvas.shape == (3 * cell, 4 * cell, 3)
    centres = [
        canvas[y, x]
        for y in range(cell // 2, 3 * cell, cell)
        for x in range(cell // 2, 4 * cell, cell)
    ]
    white = (255, 255, 255)
    for centre, colour in zip(centres, [*colours, white, white], strict=True):
        assert centre.tolist() == pytest.approx(colour, abs=8)
    prompt = bfl.submitted[0]["prompt"]
    assert isinstance(prompt, str)
    assert "ring 08 and ring 09 of image 2." in prompt


@pytest.mark.parametrize("options", [{"try_on": False}, {"scene_from_appointments": True}])
def test_without_try_on_the_user_is_a_reference_image_of_flux_2(
    bfl: FakeBfl, options: dict[str, object]
) -> None:
    render(generator(bfl, **options), outfit(), DressCode.BUSINESS, person=photo("me"))

    assert bfl.submit_paths == ["/v1/flux-2-pro"]
    [body] = bfl.submitted
    assert body["input_image"] == sent("me")
    assert body["input_image_2"] == sent("grey-sweater")
    assert "person" not in body and "garment" not in body


def test_an_unreadable_photo_is_not_submitted_for_a_try_on(bfl: FakeBfl) -> None:
    broken = Image(b"not an image", "image/jpeg")
    red = encoded(solid(RED))

    with pytest.raises(ImageGenerationFailed, match="reference photo is not a"):
        render(generator(bfl), garments(red, broken, red), person=photo("me"))
    with pytest.raises(ImageGenerationFailed, match="reference photo is not a"):
        render(generator(bfl), outfit(), person=broken)

    assert bfl.submitted == []
