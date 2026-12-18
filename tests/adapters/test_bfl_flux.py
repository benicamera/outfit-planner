import base64
import hashlib
from collections.abc import Iterator
from dataclasses import dataclass, field

import cv2
import numpy as np
import pytest

from outfit_planner.adapters.outbound.imaging.bfl_flux import (
    DEFAULT_SCENES,
    MAX_INPUT_IMAGES,
    BflFluxImageGenerator,
    BflSettings,
    assign_references,
    build_prompt,
)
from outfit_planner.application.ports import Image, ImageGenerationFailed
from outfit_planner.domain.errors import InvalidSettings
from outfit_planner.domain.wardrobe import Category, ClothingItem, DressCode, ItemDetails
from tests.adapters.fake_bfl import (
    API_KEY,
    JPEG,
    FakeBfl,
    redirect,
    reply,
    running,
)
from tests.adapters.fake_bfl import TASK_ID as TASK
from tests.builders import EVERY_CODE, item


@dataclass
class FakeTime:
    """A clock that only moves when the generator sleeps."""

    now: float = 0
    sleeps: list[float] = field(default_factory=list[float])

    def sleep(self, seconds: float) -> None:
        self.sleeps.append(seconds)
        self.now += seconds

    def monotonic(self) -> float:
        return self.now


@pytest.fixture(autouse=True)
def no_proxy(monkeypatch: pytest.MonkeyPatch) -> None:
    """The fake API is local, so a proxy set in the environment must not see it."""
    monkeypatch.setenv("no_proxy", "*")


@pytest.fixture
def bfl() -> Iterator[FakeBfl]:
    with running() as fake:
        yield fake


@pytest.fixture
def clock() -> FakeTime:
    return FakeTime()


def generator(bfl: FakeBfl, clock: FakeTime, **options: object) -> BflFluxImageGenerator:
    settings = BflSettings(endpoint=bfl.base_url, **options)  # type: ignore[arg-type]
    return BflFluxImageGenerator(API_KEY, settings, sleep=clock.sleep, monotonic=clock.monotonic)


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


def test_renders_an_outfit_from_its_photos(bfl: FakeBfl, clock: FakeTime) -> None:
    image = generator(bfl, clock).generate(outfit())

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


def test_the_user_is_image_1_and_the_items_follow(bfl: FakeBfl, clock: FakeTime) -> None:
    me = photo("me")

    generator(bfl, clock).generate(outfit(), person=me)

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
def test_the_scene_follows_the_days_dress_code(
    bfl: FakeBfl, clock: FakeTime, code: DressCode
) -> None:
    generator(bfl, clock).generate(outfit(), occasion=code)

    prompt = bfl.submitted[0]["prompt"]
    assert isinstance(prompt, str)
    assert f"stands {DEFAULT_SCENES[code.name.lower()]}, facing" in prompt


def test_a_scene_from_the_settings_replaces_its_default(bfl: FakeBfl, clock: FakeTime) -> None:
    scenes = {"business": "in a glass meeting room"}

    generator(bfl, clock, scenes=scenes).generate(outfit(), occasion=DressCode.BUSINESS)
    generator(bfl, clock, scenes=scenes).generate(outfit(), occasion=DressCode.FORMAL)

    first, second = (body["prompt"] for body in bfl.submitted)
    assert isinstance(first, str) and isinstance(second, str)
    assert "stands in a glass meeting room," in first
    assert f"stands {DEFAULT_SCENES['formal']}," in second


def test_the_model_and_size_come_from_the_settings(bfl: FakeBfl, clock: FakeTime) -> None:
    generator(bfl, clock, model="flux-2-max", width=1024, height=1024).generate(outfit())

    assert bfl.submit_paths == ["/v1/flux-2-max"]
    assert (bfl.submitted[0]["width"], bfl.submitted[0]["height"]) == (1024, 1024)


def test_polls_with_the_key_and_downloads_without_it(bfl: FakeBfl, clock: FakeTime) -> None:
    bfl.statuses = ["Pending", "Reasoning", "Generating", "Ready"]

    generator(bfl, clock).generate(outfit())

    assert bfl.polls == 4
    assert bfl.poll_keys == [API_KEY] * 4
    assert bfl.download_keys == [None]
    assert clock.sleeps == [0.5, 0.75, 1.125]


def test_the_poll_interval_is_capped(bfl: FakeBfl, clock: FakeTime) -> None:
    bfl.statuses = ["Pending"] * 10 + ["Ready"]

    generator(bfl, clock, max_poll_s=2).generate(outfit())

    assert max(clock.sleeps) == 2


def test_a_task_that_never_finishes_times_out(bfl: FakeBfl, clock: FakeTime) -> None:
    bfl.statuses = ["Pending"]

    with pytest.raises(ImageGenerationFailed, match="did not finish within 10 s"):
        generator(bfl, clock, timeout_s=10).generate(outfit())

    assert clock.now <= 10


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
def test_a_task_that_ends_without_an_image_fails(
    bfl: FakeBfl, clock: FakeTime, status: str
) -> None:
    bfl.statuses = ["Pending", status]

    with pytest.raises(ImageGenerationFailed, match=status):
        generator(bfl, clock).generate(outfit())

    assert bfl.download_keys == []


def test_a_failed_task_reports_bfls_reason(bfl: FakeBfl, clock: FakeTime) -> None:
    bfl.statuses = ["Error"]
    bfl.poll_extra = {"error": "invalid_image"}

    with pytest.raises(ImageGenerationFailed, match="Error: invalid_image"):
        generator(bfl, clock).generate(outfit())


def test_an_unknown_status_is_polled_again(bfl: FakeBfl, clock: FakeTime) -> None:
    bfl.statuses = ["Queued", "Ready"]

    assert generator(bfl, clock).generate(outfit()).data == JPEG


@pytest.mark.parametrize(
    ("status", "body", "reason"),
    [
        (402, {"message": "Your account does not have enough credits"}, "402: Your account"),
        (403, {"detail": "Forbidden"}, "403: Forbidden"),
        (422, {"detail": [{"loc": ["body", "width"], "msg": "bad"}]}, "422: .*width"),
        (429, {"message": "Too many concurrent requests"}, "429: Too many"),
        (500, {"message": "boom"}, "500: boom"),
    ],
)
def test_a_refused_submission_fails_with_the_reason(
    bfl: FakeBfl, clock: FakeTime, status: int, body: object, reason: str
) -> None:
    bfl.submit_reply = reply(status, body)

    with pytest.raises(ImageGenerationFailed, match=reason):
        generator(bfl, clock).generate(outfit())

    assert bfl.polls == 0


def test_a_wrong_key_fails(bfl: FakeBfl, clock: FakeTime) -> None:
    wrong = BflFluxImageGenerator("bfl_wrong", BflSettings(endpoint=bfl.base_url), clock.sleep)

    with pytest.raises(ImageGenerationFailed, match="401: Not authenticated"):
        wrong.generate(outfit())


def test_a_submission_without_a_polling_url_fails(bfl: FakeBfl, clock: FakeTime) -> None:
    bfl.submit_reply = reply(200, {"id": "task-123"})

    with pytest.raises(ImageGenerationFailed, match="polling_url"):
        generator(bfl, clock).generate(outfit())


def test_rate_limits_and_server_errors_while_polling_are_waited_out(
    bfl: FakeBfl, clock: FakeTime
) -> None:
    bfl.poll_replies = [reply(429, {"message": "slow down"}), reply(503, {"message": "busy"})]

    assert generator(bfl, clock).generate(outfit()).data == JPEG
    assert bfl.polls == 4


def test_a_client_error_while_polling_fails_at_once(bfl: FakeBfl, clock: FakeTime) -> None:
    bfl.poll_replies = [reply(401, {"detail": "Not authenticated"})]

    with pytest.raises(ImageGenerationFailed, match="401"):
        generator(bfl, clock).generate(outfit())

    assert bfl.polls == 1


def test_the_key_is_not_sent_to_a_foreign_polling_url(bfl: FakeBfl, clock: FakeTime) -> None:
    bfl.polling_url = "https://attacker.example/v1/get_result?id=task-123"

    with pytest.raises(ImageGenerationFailed, match="unexpected host"):
        generator(bfl, clock).generate(outfit())


def test_a_ready_task_without_a_sample_fails(bfl: FakeBfl, clock: FakeTime) -> None:
    bfl.statuses = ["Ready"]
    bfl.sample_url = ""

    with pytest.raises(ImageGenerationFailed, match="no sample"):
        generator(bfl, clock).generate(outfit())


def test_a_sample_that_is_not_a_web_url_fails(bfl: FakeBfl, clock: FakeTime) -> None:
    bfl.sample_url = "file:///etc/passwd"

    with pytest.raises(ImageGenerationFailed, match="not a web URL"):
        generator(bfl, clock).generate(outfit())


def test_an_expired_sample_fails(bfl: FakeBfl, clock: FakeTime) -> None:
    bfl.sample_url = f"{bfl.base_url}/expired/sample.jpeg"

    with pytest.raises(ImageGenerationFailed, match="could not be downloaded"):
        generator(bfl, clock).generate(outfit())


def test_png_output_is_asked_for_and_typed(bfl: FakeBfl, clock: FakeTime) -> None:
    bfl.image = b"\x89PNG fake"
    bfl.image_type = "application/octet-stream"

    image = generator(bfl, clock, output_format="png").generate(outfit())

    assert bfl.submitted[0]["output_format"] == "png"
    assert image == Image(b"\x89PNG fake", "image/png")


def test_an_empty_outfit_is_not_submitted(bfl: FakeBfl, clock: FakeTime) -> None:
    with pytest.raises(ImageGenerationFailed):
        generator(bfl, clock).generate([])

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
        {"width": 4096, "height": 4096},
        {"output_format": "webp"},
        {"endpoint": "ftp://api.bfl.ai"},
        {"model": "../v2/other"},
        {"max_references": 9},
        {"max_references": 0},
        {"timeout_s": 0},
        {"endpoint": "http://api.bfl.ai"},
        {"safety_tolerance": 6},
        {"safety_tolerance": -1},
        {"reference_max_pixels": 100},
        {"scenes": {"party": "on a dance floor"}},
    ],
)
def test_impossible_settings_are_refused(options: dict[str, object]) -> None:
    with pytest.raises(InvalidSettings):
        BflSettings(**options)  # type: ignore[arg-type]


def test_a_key_is_required() -> None:
    with pytest.raises(ValueError):
        BflFluxImageGenerator("")


def test_prompt_upsampling_can_be_turned_on(bfl: FakeBfl, clock: FakeTime) -> None:
    generator(bfl, clock, prompt_upsampling=True).generate(outfit())

    assert "disable_pup" not in bfl.submitted[0]


def test_big_photos_are_shrunk_before_they_are_sent(bfl: FakeBfl, clock: FakeTime) -> None:
    big = np.full((2000, 1500, 3), 90, np.uint8)
    ok, data = cv2.imencode(".jpg", big)
    assert ok
    items = [(clothing, Image(data.tobytes(), "image/jpeg")) for clothing, _ in outfit()]

    generator(bfl, clock, reference_max_pixels=256 * 256).generate(items)

    sent_photo = base64.b64decode(str(bfl.submitted[0]["input_image"]))
    pixels = cv2.imdecode(np.frombuffer(sent_photo, np.uint8), cv2.IMREAD_COLOR)
    assert pixels is not None
    assert pixels.shape[0] * pixels.shape[1] <= 256 * 256


def test_a_photo_that_is_no_image_is_not_submitted(bfl: FakeBfl, clock: FakeTime) -> None:
    items = [(clothing, Image(b"not an image", "image/jpeg")) for clothing, _ in outfit()]

    with pytest.raises(ImageGenerationFailed, match="not readable"):
        generator(bfl, clock).generate(items)

    assert bfl.submitted == []


def test_the_safety_tolerance_and_a_content_seed_are_sent(bfl: FakeBfl, clock: FakeTime) -> None:
    generator(bfl, clock, safety_tolerance=4).generate(outfit())
    generator(bfl, clock, safety_tolerance=4).generate(outfit())
    generator(bfl, clock, safety_tolerance=4).generate(outfit(), occasion=DressCode.FORMAL)

    first, again, formal = bfl.submitted
    assert first["safety_tolerance"] == 4
    assert isinstance(first["seed"], int) and 0 <= first["seed"] < 2**31
    assert again["seed"] == first["seed"]
    assert formal["seed"] != first["seed"]


def test_a_redirect_to_another_host_does_not_get_the_key(bfl: FakeBfl, clock: FakeTime) -> None:
    other_host = bfl.base_url.replace("127.0.0.1", "localhost")
    bfl.poll_replies = [redirect(f"{other_host}/elsewhere/{TASK}")]

    assert generator(bfl, clock).generate(outfit()).data == JPEG
    assert bfl.elsewhere_keys == [None]


def test_a_redirect_on_the_api_host_keeps_the_key(bfl: FakeBfl, clock: FakeTime) -> None:
    bfl.poll_replies = [redirect(f"{bfl.base_url}/elsewhere/{TASK}")]

    assert generator(bfl, clock).generate(outfit()).data == JPEG
    assert bfl.elsewhere_keys == [API_KEY]


def test_a_rate_limit_while_polling_waits_as_long_as_asked(bfl: FakeBfl, clock: FakeTime) -> None:
    bfl.poll_replies = [
        reply(429, {"message": "slow down"}, **{"Retry-After": "7"}),
        reply(429, {"message": "slow down"}, **{"Retry-After": "3600"}),
        reply(503, {"message": "busy"}, **{"Retry-After": "Wed, 21 Oct 2026 07:28:00 GMT"}),
    ]

    generator(bfl, clock, timeout_s=300).generate(outfit())

    assert clock.sleeps[:3] == [7, 60, 1.125]


def test_the_cost_of_a_task_is_logged(
    bfl: FakeBfl, clock: FakeTime, caplog: pytest.LogCaptureFixture
) -> None:
    bfl.submit_extra = {"cost": 4.5, "input_mp": 3.1, "output_mp": 0.79}

    with caplog.at_level("INFO"):
        generator(bfl, clock).generate(outfit())

    assert "4.5 credits, 3.1 input MP, 0.79 output MP" in caplog.text
