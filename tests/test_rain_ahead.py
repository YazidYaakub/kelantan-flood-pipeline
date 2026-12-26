"""Forecast rain must be what was known on the issue day, and must never change afterwards."""

import json
from datetime import UTC, date, datetime, timedelta
from urllib.error import HTTPError
from urllib.parse import parse_qs, urlparse

import duckdb
import pytest

from flood import rain, rain_ahead

SAVED_DAY, OLD_DAY = date(2025, 11, 20), date(2019, 11, 20)


class Service:
    """Forecasts N mm for a day when asked N days ahead, and 50 mm once the day is there."""

    def __init__(self, monkeypatch, folder):
        self.asked, self.refuses, self.unknown = [], False, set()
        monkeypatch.setattr(rain, "fetched", self.open)
        folder.mkdir(exist_ok=True)
        rain.write([(OLD_DAY, 102.0, 6.0, 102.05, 6.05, 1.0)], folder / "2019-01-01.final.parquet")

    def open(self, url):
        self.asked.append(url)
        if self.refuses:
            raise HTTPError(url, 429, "Too many", None, None)
        query = {k: v[0] for k, v in parse_qs(urlparse(url).query).items()}
        first, last = (date.fromisoformat(query[k]) for k in ("start_date", "end_date"))
        days = [first + timedelta(n) for n in range((last - first).days + 1)]
        if "hourly" in query:
            hours = [f"{d}T{h:02d}:00" for d in days for h in range(24)]
            answer = {"time": hours}
            for name in query["hourly"].split(","):
                ahead = int(name[-1])
                answer[name] = [
                    None if h[:10] in self.unknown and h.endswith("T05:00") else ahead / 24
                    for h in hours
                ]
            found = {"hourly": answer}
        else:
            found = {
                "daily": {"time": [str(d) for d in days], "precipitation_sum": [50] * len(days)}
            }
        return json.dumps([found] * (query["latitude"].count(",") + 1))


@pytest.fixture
def service(monkeypatch, tmp_path):
    return Service(monkeypatch, tmp_path / "rain")


def read(day, folder):
    file = rain_ahead.file_of(day, folder)
    return {
        lead: (mm, kind)
        for lead, mm, kind in duckdb.sql(f"SELECT lead, mm, kind FROM '{file}'").fetchall()
    }


def test_only_forecasts_that_were_out_by_the_issue_day_count(service, tmp_path):
    assert rain_ahead.fetch([SAVED_DAY], tmp_path / "rain") == []
    # The issue day as forecast 1 day before it, the next one 2 days before it, and so on.
    assert read(SAVED_DAY, tmp_path / "rain") == {
        1: (pytest.approx(1 + 2), "saved"),
        2: (pytest.approx(1 + 2 + 3), "saved"),
        3: (pytest.approx(1 + 2 + 3 + 4), "saved"),
    }


def test_older_days_say_that_the_archive_stands_in(service, tmp_path):
    rain_ahead.fetch([OLD_DAY], tmp_path / "rain")
    assert read(OLD_DAY, tmp_path / "rain")[1] == (100, "stand-in")


def test_todays_forecast_is_kept_as_it_was(service, tmp_path):
    today = datetime.now(UTC).date()
    rain_ahead.fetch([today], tmp_path / "rain")
    assert read(today, tmp_path / "rain")[1] == (100, "live")
    service.asked.clear()
    assert rain_ahead.fetch([today, today], tmp_path / "rain") == []
    assert service.asked == []


def test_a_day_with_a_missing_hour_has_no_forecast(service, tmp_path):
    service.unknown = {str(SAVED_DAY + timedelta(2))}
    assert rain_ahead.fetch([SAVED_DAY], tmp_path / "rain") == [SAVED_DAY]


def test_a_refused_server_is_reported_not_hidden(service, tmp_path):
    service.refuses = True
    assert rain_ahead.fetch([SAVED_DAY], tmp_path / "rain") == [SAVED_DAY]
    assert not rain_ahead.file_of(SAVED_DAY, tmp_path / "rain").exists()
