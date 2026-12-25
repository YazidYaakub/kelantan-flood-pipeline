"""Which Monsoon a day belongs to. A Monsoon is named after the year it starts in."""

from datetime import date

DRY_SEASON = (8, 9, 10)  # months, just before the Monsoon
RUNS_INTO = 3  # the last month of a Monsoon, in the next calendar year
ENDED = {2024: date(2024, 12, 31), 2025: date(2025, 12, 31)}  # covered in part only


def monsoon_of(day: date) -> int:
    return day.year - (day.month <= RUNS_INTO)


def span(monsoon: int) -> tuple[date, date]:
    """The first and last day whose Passes are mapped."""
    return date(monsoon, 11, 1), ENDED.get(monsoon, date(monsoon + 1, RUNS_INTO, 31))
