"""The image generator when no API key is configured."""

from __future__ import annotations

from collections.abc import Sequence

from outfit_planner.application.ports import Image, ImageGenerationFailed, RenderJob, Submission
from outfit_planner.domain.wardrobe import ClothingItem, DressCode


class NoImageGenerator:
    """Satisfies `OutfitImageGenerator` by refusing, with the reason it was given."""

    def __init__(self, reason: str) -> None:
        self.reason = reason

    def start(
        self,
        items: Sequence[tuple[ClothingItem, Image]],
        occasion: DressCode | None = None,
        person: Image | None = None,
    ) -> Submission:
        raise ImageGenerationFailed(self.reason)

    def check(self, job: RenderJob) -> Image | None:
        raise ImageGenerationFailed(self.reason)
