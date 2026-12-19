"""Bytes in a folder on disk."""

from __future__ import annotations

import hashlib
import mimetypes
import os
import sys
import tempfile
from collections.abc import Generator
from contextlib import contextmanager
from pathlib import Path

if sys.platform == "win32":
    import msvcrt
else:
    import fcntl

from outfit_planner.application.ports import Image, PhotoUnavailable
from outfit_planner.domain.outfit import OutfitKey
from outfit_planner.domain.wardrobe import PhotoRef

UNKNOWN_MEDIA_TYPE = "application/octet-stream"


def write_atomically(path: Path, data: bytes) -> None:
    """Writes a temporary file first and moves it into place, so a crash never leaves half
    a file. Each write has its own temporary file, so two writers never share one. Its name
    starts with a dot and ends in `.tmp`, so no pattern for real files matches it."""
    path.parent.mkdir(parents=True, exist_ok=True)
    handle, name = tempfile.mkstemp(dir=path.parent, prefix=f".{path.name}.", suffix=".tmp")
    temporary = Path(name)
    try:
        with os.fdopen(handle, "wb") as file:
            file.write(data)
        temporary.replace(path)
    except BaseException:
        temporary.unlink(missing_ok=True)
        raise


@contextmanager
def folder_lock(directory: Path) -> Generator[None]:
    """Holds an exclusive lock on the folder while the block runs, so a whole command reads
    and writes its files alone. The system drops the lock if the process dies."""
    directory.mkdir(parents=True, exist_ok=True)
    with open(directory / ".lock", "a+b") as handle:
        if sys.platform == "win32":
            handle.seek(0)
            msvcrt.locking(handle.fileno(), msvcrt.LK_LOCK, 1)
        else:
            fcntl.flock(handle, fcntl.LOCK_EX)
        yield


class FilePhotoStore:
    """Satisfies `ItemPhotoStore`. Each photo is `<sha256>.<ext>`, the extension from its
    media type, so the media type comes back from the name."""

    def __init__(self, directory: Path) -> None:
        self.directory = directory

    def put(self, photo: Image) -> PhotoRef:
        ref = PhotoRef(hashlib.sha256(photo.data).hexdigest())
        extension = mimetypes.guess_extension(photo.media_type) or ".bin"
        path = self.directory / f"{ref}{extension}"
        if not path.exists():
            write_atomically(path, photo.data)
        return ref

    def get(self, ref: PhotoRef) -> Image:
        found = sorted(self.directory.glob(f"{ref}.*"))
        if not found:
            raise PhotoUnavailable(f"no photo {ref} in {self.directory}")
        try:
            data = found[0].read_bytes()
        except OSError as error:
            raise PhotoUnavailable(f"cannot read {found[0]}: {error.strerror}") from error
        media_type, _ = mimetypes.guess_type(found[0].name)
        return Image(data, media_type or UNKNOWN_MEDIA_TYPE)


class FileUserPhoto:
    """Satisfies `UserPhotoStore`. The folder holds the one photo as `<sha256>.<ext>`;
    setting a new photo removes the old one after the new one is in place."""

    def __init__(self, directory: Path) -> None:
        self.photos = FilePhotoStore(directory)

    def get(self) -> tuple[PhotoRef, Image] | None:
        found = sorted(self.photos.directory.glob("[!.]*.*"))
        if not found:
            return None
        ref = PhotoRef(found[0].name.split(".")[0])
        return ref, self.photos.get(ref)

    def put(self, photo: Image) -> PhotoRef:
        ref = self.photos.put(photo)
        for old in self.photos.directory.glob("[!.]*.*"):
            if old.name.split(".")[0] != ref:
                old.unlink()
        return ref


class FileImageStore:
    """Satisfies `ImageStore`. Each generated image is `<outfit key>.<ext>`, the extension
    from its media type, so the media type comes back from the name."""

    def __init__(self, directory: Path) -> None:
        self.directory = directory

    def get(self, key: OutfitKey) -> Image | None:
        found = sorted(self.directory.glob(f"{key}.*"))
        if not found:
            return None
        media_type, _ = mimetypes.guess_type(found[0].name)
        return Image(found[0].read_bytes(), media_type or UNKNOWN_MEDIA_TYPE)

    def put(self, key: OutfitKey, image: Image) -> None:
        extension = mimetypes.guess_extension(image.media_type) or ".bin"
        write_atomically(self.directory / f"{key}{extension}", image.data)

    def path(self, key: OutfitKey) -> Path | None:
        """Where the image is on disk, for a command line to show."""
        found = sorted(self.directory.glob(f"{key}.*"))
        return found[0] if found else None
