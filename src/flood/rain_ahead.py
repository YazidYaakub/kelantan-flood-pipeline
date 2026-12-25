"""The rain that was forecast on a given day, for that day and the ones after it.

The forecasts are ECMWF's, from Open-Meteo. What was forecast how long ahead is kept only since
February 2024. For older days the archive stands in: the shortest forecast of each day, which is
better than what anybody knew days before. Each file says which of the two it holds.
"""

import json
from datetime import UTC, date, datetime, timedelta
from pathlib import Path

import duckdb

from flood import rain

LEADS = (1, 2, 3)
SAVED_SINCE = date(2024, 2, 7)
STAND_IN, SAVED, LIVE = "stand-in", "saved", "live"
SAVED_SOURCE = "https://previous-runs-api.open-meteo.com/v1/forecast"
ARCHIVE = "https://historical-forecast-api.open-meteo.com/v1/forecast"
LIVE_SOURCE = "https://api.open-meteo.com/v1/forecast"
DAYS = max(LEADS) + 1  # the issue day itself, and those after it


def file_of(issue: date, folder: Path) -> Path:
    return folder / "ahead" / f"{issue}.parquet"


def fetch(issues: list[date], folder: Path) -> list[date]:
    """Saves the forecast made on each day. Returns the days there is no forecast for.

    A day that was saved is never fetched again: a forecast must not change afterwards.
    """
    today = datetime.now(UTC).date()
    wanted = sorted({d for d in issues if not file_of(d, folder).exists()})
    for kind, days in {
        STAND_IN: [d for d in wanted if d < SAVED_SINCE],
        SAVED: [d for d in wanted if SAVED_SINCE <= d < today],
        LIVE: [d for d in wanted if d == today],
    }.items():
        for group in _close_together(days):
            try:
                _fetch(group, kind, folder)
            except OSError as e:  # those days are returned as missing
                print(f"no forecast rain from {group[0]} to {group[-1]}: {e}", flush=True)
    return [d for d in wanted if not file_of(d, folder).exists()]


def _close_together(days: list[date]) -> list[list[date]]:
    groups: list[list[date]] = []
    for day in days:
        if groups and day - groups[-1][0] < timedelta(60) and day - groups[-1][-1] < timedelta(20):
            groups[-1].append(day)
        else:
            groups.append([day])
    return groups


def _fetch(issues: list[date], kind: str, folder: Path) -> None:
    squares = rain.squares(folder)
    places, nearest = rain.points(squares)
    first, last = issues[0], issues[-1] + timedelta(DAYS - 1)
    when = f"start_date={first}&end_date={last}"
    if kind == SAVED:
        # What had been forecast 24 hours or more before the issue day, for that day itself, and
        # a day longer for each day after it. All of it was out when the issue day began.
        names = [f"precipitation_previous_day{n + 1}" for n in range(DAYS)]
        url = f"{SAVED_SOURCE}?{places}&hourly={','.join(names)}&models=ecmwf_ifs025&{when}"
        answers = [_daily(a["hourly"], names) for a in _ask(url)]
    elif kind == STAND_IN:
        url = f"{ARCHIVE}?{places}&daily=precipitation_sum&models=ecmwf_ifs&{when}"
        answers = [_same_for_all(a["daily"]) for a in _ask(url)]
    else:
        url = f"{LIVE_SOURCE}?{places}&daily=precipitation_sum&models=ecmwf_ifs025&{when}"
        answers = [_same_for_all(a["daily"]) for a in _ask(url)]
    for issue in issues:
        days = [issue + timedelta(n) for n in range(DAYS)]
        fell = [[a[n].get(str(d)) for n, d in enumerate(days)] for a in answers]
        if any(mm is None for point in fell for mm in point):
            continue
        rows = [
            (issue, lead, *square, float(sum(fell[i][: lead + 1])), kind)
            for square, i in zip(squares, nearest, strict=True)
            for lead in LEADS
        ]
        write(rows, file_of(issue, folder))


def _ask(url: str) -> list[dict]:
    found = json.loads(rain.fetched(f"{url}&timezone=UTC"))
    return found if isinstance(found, list) else [found]


def _daily(hourly: dict, names: list[str]) -> list[dict]:
    """For each lead, millimetres by day. A day with a missing hour is left out."""
    found = []
    for name in names:
        by_day: dict[str, list] = {}
        for hour, mm in zip(hourly["time"], hourly[name], strict=True):
            by_day.setdefault(hour[:10], []).append(mm)
        found.append({d: None if None in mm else sum(mm) for d, mm in by_day.items()})
    return found


def _same_for_all(daily: dict) -> list[dict]:
    return [dict(zip(daily["time"], daily["precipitation_sum"], strict=True))] * DAYS


def write(rows: list[tuple], file: Path) -> None:
    file.parent.mkdir(parents=True, exist_ok=True)
    db = duckdb.connect()
    db.execute(
        "CREATE TABLE ahead (issue_day DATE, lead INTEGER, west DOUBLE, south DOUBLE, "
        "east DOUBLE, north DOUBLE, mm DOUBLE, kind VARCHAR)"
    )
    db.executemany("INSERT INTO ahead VALUES (?, ?, ?, ?, ?, ?, ?, ?)", rows)
    part = file.with_suffix(".part")
    db.execute(f"COPY ahead TO '{part}' (FORMAT parquet)")
    part.rename(file)
