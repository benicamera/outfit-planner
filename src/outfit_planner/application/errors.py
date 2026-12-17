"""Errors raised by use cases."""

from outfit_planner.domain.errors import DomainError


class NoSuggestionsForDay(DomainError):
    """An outfit was chosen for a day that has no suggestions."""


class UnknownSuggestion(DomainError):
    """The chosen outfit is not one of the day's suggestions."""


class RankerContractViolated(DomainError):
    """The ranker returned an outfit that was not on the shortlist."""


class UnknownItem(DomainError):
    """No clothing item with that id exists."""
