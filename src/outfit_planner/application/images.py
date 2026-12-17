from outfit_planner.application.ports import Image, ImageStore
from outfit_planner.domain.outfit import OutfitKey


class GetOutfitImage:
    """The generated image of an outfit, or None while it has not been rendered."""

    def __init__(self, images: ImageStore) -> None:
        self._images = images

    def __call__(self, key: OutfitKey) -> Image | None:
        return self._images.get(key)
