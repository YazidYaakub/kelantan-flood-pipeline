from datetime import date

import pytest

from flood.forecast import has_forecast
from flood.season import monsoon_of, span


@pytest.mark.parametrize("year", [2017, 2024, 2025, 2026])
def test_every_monsoon_is_followed_from_november_to_the_end_of_march(year):
    first, last = span(year)
    assert (first.month, first.day, last.month, last.day) == (11, 1, 3, 31)
    assert (first.year, last.year) == (year, year + 1)
    assert monsoon_of(first) == monsoon_of(last) == year


def test_a_february_flood_belongs_to_the_monsoon_that_began_the_year_before():
    assert monsoon_of(date(2022, 2, 27)) == 2021


def test_forecasts_stop_when_their_last_day_would_be_after_the_monsoon():
    assert has_forecast(date(2026, 11, 1))
    assert has_forecast(date(2027, 3, 28))
    assert not has_forecast(date(2027, 3, 29))
    assert not has_forecast(date(2026, 10, 31))
