import hashlib
from pathlib import Path

from outfit_planner.adapters.outbound.storage.files import FilePhotoStore, FileUserPhoto
from outfit_planner.application.ports import Image

PNG = Image(b"\x89PNG\r\n\x1a\nfront", "image/png")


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
