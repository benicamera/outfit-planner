import hashlib
import time
from pathlib import Path

import pytest

from outfit_planner.adapters.outbound.storage import files
from outfit_planner.adapters.outbound.storage.files import (
    FileImageStore,
    FilePhotoStore,
    FileUserPhoto,
    FolderBusy,
    folder_lock,
)
from outfit_planner.application.ports import Image, PhotoUnavailable
from outfit_planner.domain.outfit import OutfitKey

PNG = Image(b"\x89PNG\r\n\x1a\nfront", "image/png")


def test_the_folder_lock_gives_up_while_another_holds_it(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr(files, "LOCK_TIMEOUT_S", 0.3)

    with folder_lock(tmp_path):
        started = time.monotonic()
        with pytest.raises(FolderBusy), folder_lock(tmp_path):
            pass
        waited = time.monotonic() - started

    assert 0.3 <= waited < 3
    with folder_lock(tmp_path):
        pass


def test_a_photo_is_stored_under_the_hash_of_its_bytes(tmp_path: Path) -> None:
    ref = FilePhotoStore(tmp_path).put(PNG)

    assert ref == hashlib.sha256(PNG.data).hexdigest()
    assert FilePhotoStore(tmp_path).get(ref) == PNG


def test_putting_the_same_photo_twice_keeps_one_copy(tmp_path: Path) -> None:
    store = FilePhotoStore(tmp_path / "photos")

    first, second = store.put(PNG), store.put(PNG)

    assert first == second
    assert len(list((tmp_path / "photos").iterdir())) == 1


def test_a_photo_of_an_unknown_type_comes_back_as_bytes(tmp_path: Path) -> None:
    store = FilePhotoStore(tmp_path)

    ref = store.put(Image(b"raw", "application/x-unknown"))

    assert store.get(ref) == Image(b"raw", "application/octet-stream")


def test_a_photo_that_is_gone_is_unavailable(tmp_path: Path) -> None:
    store = FilePhotoStore(tmp_path)
    ref = store.put(PNG)
    for path in tmp_path.iterdir():
        path.unlink()

    with pytest.raises(PhotoUnavailable):
        store.get(ref)


JPEG = Image(b"\xff\xd8\xffme", "image/jpeg")


def test_there_is_no_user_photo_until_one_is_set(tmp_path: Path) -> None:
    assert FileUserPhoto(tmp_path / "user").get() is None


def test_a_new_user_photo_replaces_the_old_one(tmp_path: Path) -> None:
    store = FileUserPhoto(tmp_path / "user")
    store.put(PNG)

    ref = store.put(JPEG)

    assert FileUserPhoto(tmp_path / "user").get() == (ref, JPEG)
    assert ref == hashlib.sha256(JPEG.data).hexdigest()
    assert len(list((tmp_path / "user").iterdir())) == 1


def test_setting_the_same_user_photo_again_keeps_it(tmp_path: Path) -> None:
    store = FileUserPhoto(tmp_path)

    first, second = store.put(PNG), store.put(PNG)

    assert first == second
    assert store.get() == (first, PNG)


def test_a_generated_image_reads_back_with_its_media_type(tmp_path: Path) -> None:
    store = FileImageStore(tmp_path / "images")
    key = OutfitKey("abc123")

    store.put(key, PNG)

    assert store.get(key) == PNG
    assert store.path(key) == tmp_path / "images" / "abc123.png"


def test_an_image_not_yet_generated_is_none(tmp_path: Path) -> None:
    store = FileImageStore(tmp_path / "images")

    assert store.get(OutfitKey("abc123")) is None
    assert store.path(OutfitKey("abc123")) is None
