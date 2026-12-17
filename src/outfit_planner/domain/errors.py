"""Domain errors."""


class DomainError(Exception):
    """Base class for violations of a business rule."""


class InvalidClothingItem(DomainError):
    """A clothing item was described with impossible attributes."""


class InvalidOutfit(DomainError):
    """A set of items does not form a wearable outfit."""


class IncompleteWardrobe(DomainError):
    """The wardrobe cannot form a single valid outfit."""
