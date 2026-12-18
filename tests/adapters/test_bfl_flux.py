import base64
from collections.abc import Iterator
from dataclasses import dataclass, field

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
from tests.adapters.fake_bfl import API_KEY, JPEG, FakeBfl, reply, running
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
    return Image(f"photo of {name}".encode(), "image/jpeg")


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
    assert body["input_image"] == base64.b64encode(b"photo of grey-sweater").decode()
    assert body["input_image_2"] == base64.b64encode(b"photo of blue-jeans").decode()
    assert body["input_image_3"] == base64.b64encode(b"photo of white-sneakers").decode()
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
    me = Image(b"photo of me", "image/jpeg")

    generator(bfl, clock).generate(outfit(), person=me)

    [body] = bfl.submitted
    assert body["input_image"] == base64.b64encode(b"photo of me").decode()
    assert body["input_image_2"] == base64.b64encode(b"photo of grey-sweater").decode()
    assert body["input_image_4"] == base64.b64encode(b"photo of white-sneakers").decode()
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
