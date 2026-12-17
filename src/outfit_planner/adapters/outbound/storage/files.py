"""Bytes in a folder on disk."""

from __future__ import annotations

import hashlib
import mimetypes
from pathlib import Path

from outfit_planner.application.ports import Image
from outfit_planner.domain.wardrobe import PhotoRef

UNKNOWN_MEDIA_TYPE = "application/octet-stream"


def write_atomically(path: Path, data: bytes) -> None:
    """Writes a temporary file first and moves it into place, so a crash never leaves half
    a file. The temporary name starts with a dot, so no pattern for real files matches it."""
    path.parent.mkdir(parents=True, exist_ok=True)
    temporary = path.with_name(f".{path.name}.tmp")
    temporary.write_bytes(data)
    temporary.replace(path)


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
            raise FileNotFoundError(f"no photo {ref} in {self.directory}")
        media_type, _ = mimetypes.guess_type(found[0].name)
        return Image(found[0].read_bytes(), media_type or UNKNOWN_MEDIA_TYPE)
