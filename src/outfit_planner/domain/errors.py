"""Errors the domain and the use cases raise. Callers branch on the type."""


class DomainError(Exception):
    """Base class for every rule the domain refuses."""


class InvalidItem(DomainError):
    """A clothing item's fields break a rule, such as warmth outside 1 to 5."""


class InvalidOutfit(DomainError):
    """The items do not form a wearable outfit."""


class NotEnoughOutfits(DomainError):
    """The curator's candidates did not yield three distinct, valid outfits."""


class AlreadyWorn(DomainError):
    """The day's outfit is already worn, so no new round can be offered."""


class InvalidChoice(DomainError):
    """The chosen index does not name one of the current three outfits."""


class UnknownItem(DomainError):
    """An item id is not in the wardrobe."""


class DayNotFound(DomainError):
    """No suggestion has been curated for the day."""
