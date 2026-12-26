"""The steps, one command each:

python -m flood places                        save buildings, roads, rivers and districts
python -m flood news AREA YEAR                the Directions with new Passes
python -m flood map AREA YEAR DIRECTION       Flood maps of one Monsoon from one Direction
python -m flood land AREA                     height, slope, land cover, distance to rivers
python -m flood history AREA                  how often each Cell flooded before each Monsoon
python -m flood rain AREA                     rain and forecast rain before every Pass
python -m flood cells AREA [YEAR]             match a sample of Cells with what was known before
python -m flood dataset AREA                  the Training dataset
python -m flood choose AREA                   compare the models on earlier Monsoons, once
python -m flood look-back AREA                what the model would have said in 2026
python -m flood learn AREA                    score, compare and train again after new Passes
python -m flood forecast AREA [DAY]           the Forecast of today, or of another issue day
python -m flood risk AREA                     the flood risk map, for a very wet week
python -m flood risk-test AREA                score it on Monsoons it never saw, each only once
python -m flood finish AREA                   the results and their check
python -m flood wanted AREA                   which saved Forecasts the daily run needs
python -m flood page AREA                     pictures and numbers for the web page
"""

import argparse
import json
import os
import sys
import time
from contextlib import contextmanager
from datetime import UTC, date, datetime, timedelta
from pathlib import Path

from flood import overture, pipeline
from flood.area import AREAS
from flood.season import monsoon_of

DATA = Path(os.environ.get("FLOOD_DATA", "data"))
OUT = Path(os.environ.get("FLOOD_OUT", "out"))
DATABASE = os.environ.get("DATABASE_URL", "postgresql://postgres:local-only@127.0.0.1:5434/flood")


@contextmanager
def timed(area: str, step: str):
    """Notes how long a step took, for the Replay."""
    began = time.monotonic()
    yield
    file = OUT / area / "seconds" / f"{step}.json"
    file.parent.mkdir(parents=True, exist_ok=True)
    file.write_text(f"{time.monotonic() - began:.1f}\n")


def places() -> None:
    overture.extract(DATA / "overture" / overture.RELEASE)


def land(area: str) -> None:
    from flood.catalogue import ground
    from flood.run import land

    with timed(area, "land"):
        land(AREAS[area], ground(AREAS[area], DATA), OUT / area)


def map_monsoon(area: str, year: int, direction: str) -> list[str]:
    """Maps the Passes that are new, or whose images or rules changed."""
    from flood.catalogue import kept_places, listed, monsoon

    out = OUT / area
    images, too_small = listed(AREAS[area], year, direction, kept_places(DATA))
    made = []
    if days := pipeline.outdated(images, out):
        inputs = monsoon(AREAS[area], images, days, DATA)
        made = pipeline.refresh(AREAS[area], inputs, out, DATABASE)
    file = out / "too_small" / f"{year}-{direction}.json"
    file.parent.mkdir(parents=True, exist_ok=True)
    file.write_text(json.dumps(too_small) + "\n")
    return made


def news(area: str, year: int) -> list[str]:
    """The Directions from which there are Passes to map. Fetches no images."""
    from flood.catalogue import kept_places, listed

    found = []
    for direction in ("north", "south"):
        images, _ = listed(AREAS[area], year, direction, kept_places(DATA))
        days = pipeline.outdated(images, OUT / area)
        print(f"{year} {direction}: {', '.join(map(str, days)) or 'nothing new'}", file=sys.stderr)
        found += [direction] if days else []
    return found


def count_history(area: str) -> None:
    """Only Monsoons whose Flood maps are here are counted. The others keep their counts."""
    from flood import history

    out = OUT / area
    monsoons = sorted({p["monsoon"] for p in pipeline.summaries(out).values()})
    for monsoon in monsoons:
        days = history.days_of(out, monsoon)
        if all((out / "flood_map" / f"{day}.tif").exists() for day in days):
            history.count(AREAS[area], out, monsoon)
        history.before(AREAS[area], out, monsoon)


def fetch_rain(area: str, also: list[date] = ()) -> None:
    """The rain before every issue day, and what was forecast on it."""
    from flood import cells, rain, rain_ahead

    known = cells.whole_passes(OUT / area)
    issues = sorted({t.issue for t in cells.targets(known, known)} | set(also))
    # The day before a Pass is no issue day's past, but belongs to the week before the Pass.
    for day in rain.fetch(sorted({*issues, *known}), DATA / "rain"):
        print(f"no rain from the main source for {day}")
    for day in rain_ahead.fetch(issues, DATA / "rain"):
        print(f"no forecast rain for {day}")


def match_cells(area: str, year: int | None = None) -> list[str]:
    """Samples the Passes that are new, or whose sources changed."""
    from flood import cells
    from flood.catalogue import kept_places

    out, made = OUT / area, []
    monsoons = {p["monsoon"] for p in pipeline.summaries(out).values()}
    with timed(area, "cells"):
        for monsoon in [year] if year else sorted(monsoons):
            made += cells.match(AREAS[area], kept_places(DATA), DATA / "rain", out, monsoon)
    return made


def make_dataset(area: str) -> None:
    from flood import dataset

    with timed(area, "dataset"):
        dataset.build(AREAS[area], OUT / area)


def finish(area: str) -> int:
    from flood import checker, results

    results.build(AREAS[area], OUT / area)
    return checker.report(OUT / area / "results.json")


def wanted(area: str) -> str:
    """The issue days of the saved Forecasts the daily run needs."""
    from flood import learn

    return " ".join(learn.wanted(OUT / area, datetime.now(UTC).date()))


def choose_model(area: str) -> None:
    from flood import choose

    out = OUT / area
    made = choose.choose(out)
    print(f"chosen: {made['chosen']}")  # written down before the last Monsoon is looked at
    choose.look_at_the_last(out)
    choose.put_in_use(out)


def learn_from_new(area: str) -> list[str]:
    """Goes through the Passes that were not learned from or scored yet, oldest first."""
    from flood import learn

    out = OUT / area
    new = learn.waiting_for(out)
    for day in new:
        made = learn.after_pass(out, day)
        print(f"{day}: {len(made['forecasts'])} forecasts scored, took over: {made['took_over']}")
    return [str(d) for d in new]


def look_back(area: str) -> dict:
    """What the model would have said the day before the largest flood of the Monsoon that was
    kept aside. It learned only from earlier Monsoons."""
    from flood import cells, forecast, learn, models
    from flood.catalogue import kept_places
    from flood.choose import KEPT_ASIDE

    out = OUT / area
    made = pipeline.summaries(out)
    days = [d for d in cells.whole_passes(out) if monsoon_of(d) == KEPT_ASIDE]
    day = max(days, key=lambda d: made[str(d)]["hectares"]["flooded"])
    model = models.load(out / "model" / "look_back.joblib")
    where = AREAS[area], kept_places(DATA), DATA / "rain", out
    forecast.make(*where, day - timedelta(1), model, DATABASE, into="look_back")
    (scored,) = (s for s in learn.score_forecasts(out, day, of="look_back") if s["lead"] == 1)
    (out / "look_back" / "score.json").write_text(json.dumps({"day": str(day), **scored}) + "\n")
    return scored


def make_forecast(area: str, issue: date | None = None) -> bool:
    """False if there is no Forecast: made before, outside the Monsoon, or no forecast rain."""
    from flood import forecast, models
    from flood.catalogue import kept_places

    out = OUT / area
    issue = issue or datetime.now(UTC).date()
    if not forecast.has_forecast(issue):
        print(f"{issue} or a day after it is outside the monsoon")
        return False
    fetch_rain(area, [issue])
    model = models.load(out / "model" / "in_use.joblib")
    try:
        with timed(area, "forecast"):
            made = forecast.make(
                AREAS[area], kept_places(DATA), DATA / "rain", out, issue, model, DATABASE
            )
    except LookupError as e:
        print(e)
        return False
    return made is not None


def make_risk(area: str) -> None:
    from flood import relief, risk
    from flood.catalogue import BARE_GROUND, kept_places

    where, places, out = AREAS[area], kept_places(DATA), OUT / area
    relief.make(where, [BARE_GROUND], places, out)
    risk.learn(where, places, DATA / "rain", out)
    risk.draw(where, places, DATA / "rain", out, DATABASE)


def test_risk(area: str) -> list[int]:
    from functools import partial

    from flood import risk
    from flood.catalogue import kept_places, official_grids

    official = partial(official_grids, AREAS[area], DATA)
    done = risk.test(AREAS[area], kept_places(DATA), DATA / "rain", OUT / area, official)
    return done["monsoons"] if done else []


def page(area: str) -> None:
    from flood import page
    from flood.catalogue import kept_places

    page.build(AREAS[area], kept_places(DATA), DATA / "rain", OUT / area, Path("site"))


if __name__ == "__main__":
    parser = argparse.ArgumentParser(prog="flood", description=__doc__)
    parser.formatter_class = argparse.RawDescriptionHelpFormatter
    steps = parser.add_subparsers(dest="step", required=True)
    steps.add_parser("places")
    for name in ("map", "news", "cells"):
        step = steps.add_parser(name)
        step.add_argument("area", choices=AREAS)
        step.add_argument("year", type=int, nargs="?" if name == "cells" else None)
        if name == "map":
            step.add_argument("direction", choices=["north", "south"])
    step = steps.add_parser("forecast")
    step.add_argument("area", choices=AREAS)
    step.add_argument("day", type=date.fromisoformat, nargs="?")
    for name in (
        "land",
        "history",
        "rain",
        "dataset",
        "finish",
        "wanted",
        "choose",
        "look-back",
        "learn",
        "risk",
        "risk-test",
        "page",
    ):
        steps.add_parser(name).add_argument("area", choices=AREAS)
    args = vars(parser.parse_args())
    step = args.pop("step")
    if step == "news":
        print(" ".join(news(**args)))
    elif step == "wanted":
        print(wanted(**args))
    elif step == "finish":
        sys.exit(finish(**args))
    elif step == "forecast":
        print("made" if make_forecast(args["area"], args["day"]) else "not made")
    else:
        run = {
            "places": places,
            "map": map_monsoon,
            "land": land,
            "history": count_history,
            "rain": fetch_rain,
            "cells": match_cells,
            "dataset": make_dataset,
            "choose": choose_model,
            "look-back": look_back,
            "learn": learn_from_new,
            "risk": make_risk,
            "risk-test": test_risk,
            "page": page,
        }[step]
        if (made := run(**args)) is not None:
            print("made:", made)
