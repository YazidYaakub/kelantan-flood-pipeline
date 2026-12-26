"""Which Monsoon a day belongs to. A Monsoon is named after the year it starts in."""

from datetime import date

DRY_SEASON = (8, 9, 10)  # months, just before the Monsoon
RUNS_INTO = 3  # the last month of a Monsoon, in the next calendar year


def monsoon_of(day: date) -> int:
    return day.year - (day.month <= RUNS_INTO)


def span(monsoon: int) -> tuple[date, date]:
    """The first and last day whose Passes are mapped."""
    return date(monsoon, 11, 1), date(monsoon + 1, RUNS_INTO, 31)
