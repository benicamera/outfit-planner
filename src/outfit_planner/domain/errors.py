class DomainError(Exception):
    """A rule of the domain was broken."""


class InvalidItem(DomainError):
    pass


class InvalidOutfit(DomainError):
    pass


class InvalidWeather(DomainError):
    pass


class InvalidSettings(DomainError):
    pass


class NotEnoughOutfits(DomainError):
    """The candidates did not hold three new, distinct, valid outfits."""


class AlreadyWorn(DomainError):
    """Something was worn that day, so the day cannot be re-rolled."""


class NothingToUndo(DomainError):
    """The day holds no choice, or no re-roll, to undo."""


class PastDay(DomainError):
    """The day is over, so it gets no new outfits: neither its first round nor a re-roll."""


class InvalidChoice(DomainError):
    pass


class ItemNotFound(DomainError):
    pass


class DayNotFound(DomainError):
    pass
