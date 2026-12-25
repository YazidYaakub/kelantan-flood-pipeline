"""Which Monsoon a day belongs to. A Monsoon is named after the year it starts in."""

from datetime import date, timedelta

DRY_SEASON = (8, 9, 10)  # months, just before the Monsoon
RUNS_INTO = 3  # the last month of a Monsoon, in the next calendar year


def monsoon_of(day: date) -> int:
    return day.year - (day.month <= RUNS_INTO)


def span(monsoon: int) -> tuple[date, date]:
    """The first and last day whose Passes are mapped."""
    return date(monsoon, 11, 1), date(monsoon + 1, RUNS_INTO, 31)


def has_forecast(issue: date, longest: int) -> bool:
    """Whether every day a Forecast speaks of, up to `longest` days ahead, is in its Monsoon."""
    first, last = span(monsoon_of(issue))
    return first <= issue <= last - timedelta(longest)
