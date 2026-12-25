"""Rain is fetched once, and the backup source steps in when the main one refuses."""

import json
from datetime import date, timedelta
from urllib.error import HTTPError

import duckdb
import pytest

from flood import rain

PASS = date(2026, 12, 20)
DAYS = [PASS - timedelta(n) for n in range(1, 31)]
SQUARE = (102.0, 6.0, 102.05, 6.05)


class Servers:
    """Both rain servers. `published` says which days the main one has, by kind."""

    def __init__(self, monkeypatch):
        self.published = {"final": [], "prelim": []}
        self.refuses = False
        self.saved = []
        monkeypatch.setattr(rain, "fetched", self.open)
        monkeypatch.setattr(rain, "_save", self.save)
        monkeypatch.setattr(rain.time, "sleep", lambda seconds: None)

    def open(self, url):
        if url.startswith(rain.BACKUP_SOURCE):
            points = url.split("latitude=")[1].split("&")[0].count(",") + 1
            days = [str(d) for d in sorted(DAYS)]
            daily = {"time": days, "precipitation_sum": [7] * len(days)}
            return json.dumps([{"daily": daily}] * points).encode()
        if self.refuses:
            raise HTTPError(url, 403, "Forbidden", None, None)
        kind = "final" if "/final/" in url else "prelim"
        links = [f'<a href="chirps-v3.0.{d:%Y.%m.%d}.tif">' for d in self.published[kind]]
        return "".join(links).encode()

    def save(self, source, day, file):
        self.saved.append(day)
        rain.write([(day, *SQUARE, 1.0 if "/final/" in source else 2.0)], file)


@pytest.fixture
def servers(monkeypatch):
    return Servers(monkeypatch)


def millimetres(folder):
    """What fell on each day, over all files, so a day counted twice would show."""
    return dict(duckdb.sql(f"SELECT day, sum(mm) FROM '{folder}/*.parquet' GROUP BY 1").fetchall())


def test_days_already_here_are_not_fetched_again(servers, tmp_path):
    servers.published["final"] = DAYS
    assert rain.fetch([PASS], tmp_path) == []
    assert sorted(servers.saved) == sorted(DAYS)
    servers.saved.clear()
    servers.refuses = True
    assert rain.fetch([PASS], tmp_path) == []
    assert servers.saved == []


def test_early_figures_are_replaced_by_the_final_ones(servers, tmp_path):
    servers.published = {"final": DAYS[5:], "prelim": DAYS[:5]}
    assert rain.fetch([PASS], tmp_path) == []
    assert millimetres(tmp_path)[DAYS[0]] == 2
    servers.published["final"] = DAYS
    rain.fetch([PASS], tmp_path)
    assert millimetres(tmp_path) == dict.fromkeys(DAYS, 1)


def test_the_backup_fills_days_the_main_source_refuses(servers, tmp_path):
    servers.published["final"] = DAYS[3:]
    assert rain.fetch([PASS], tmp_path) == sorted(DAYS[:3])
    servers.refuses = True
    assert rain.fetch([PASS], tmp_path) == sorted(DAYS[:3])
    assert millimetres(tmp_path) == dict.fromkeys(DAYS[3:], 1) | dict.fromkeys(DAYS[:3], 7)


def test_without_any_main_rain_the_run_stops(servers, tmp_path):
    servers.refuses = True
    with pytest.raises(OSError, match="403"):
        rain.fetch([PASS], tmp_path)
