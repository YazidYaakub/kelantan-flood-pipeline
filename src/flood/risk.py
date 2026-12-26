"""The flood risk map: where water is likely to stand after a very wet week, and what is there.

It learns from the land and from the rain of such weeks, never from where floods were before.
Three Monsoons are kept sealed: nothing here reads them until the final test, which is run once.
"""

import json
from datetime import date
from pathlib import Path

import duckdb
import numpy as np
import pandas as pd
import rasterio
from affine import Affine
from rasterio.enums import Resampling
from rasterio.warp import reproject
from scipy import ndimage
from sklearn.linear_model import LogisticRegression
from sklearn.pipeline import make_pipeline
from sklearn.preprocessing import StandardScaler

from flood import models, rain, raster
from flood.area import CELL, Area
from flood.pipeline import summaries
from flood.reached import Places, reached
from flood.run import DRY, FLOODED, PERMANENT_WATER, covered_by
from flood.score import score

VERY_WET = 150  # millimetres in the week before, on average over the state
SEALED = (2019, 2022, 2025)
LAST = 2025  # the last Monsoon that has ended
PER_KIND = 10_000  # Cells of each Pass, flooded and dry

SHAPE = "height slope above_river above_surroundings wetness curvature".split()  # see relief
OPEN = (20, 30, 40, 60, 90, 100)  # land cover that radar can see: shrubs, grass, crops, bare, ...
COVERS = [f"cover_{code}" for code in OPEN]
FACTS = [*SHAPE, "river_metres", "rain_week", *COVERS]
NO_COVER = [name for name in FACTS if name not in COVERS]
RICE = 40  # cropland

KINDS = {
    "logistic regression": lambda: make_pipeline(
        StandardScaler(), LogisticRegression(max_iter=1_000)
    ),
    **{name: kind for name, kind in models.KINDS.items() if name != "logistic regression"},
}
BEFORE, LOWER, OTHERS = RULES = (
    "where it flooded before",
    "lower land floods first",
    "where other very wet weeks flooded",  # knows past floods as well as any model could
)

LOW, MODERATE, HIGH = 1, 2, 3
UNCHECKED = 10  # added to the level of ground that radar cannot check
SHARES = {HIGH: 0.10, MODERATE: 0.20}
FINEST = 65_534  # a chance is saved in this many steps
NO_CHANCE = 65_535


def very_wet(out: Path, water: Path, places: Places) -> tuple[dict, dict]:
    """The Passes after a very wet week and how much fell: those to learn from, and the sealed."""
    whole = {date.fromisoformat(day): p for day, p in summaries(out).items() if not p["partial"]}
    fell = rain.week_before(sorted(whole), water, places.districts)
    wet = {day: mm for day, mm in fell.items() if mm is not None and mm >= VERY_WET}
    apart = ({}, {})
    for day, mm in wet.items():
        if whole[day]["monsoon"] <= LAST:
            apart[whole[day]["monsoon"] in SEALED][day] = mm
    return apart


def learn(area: Area, places: Places, water: Path, out: Path) -> dict:
    """Compares the models and the rules, leaving out one whole Monsoon at a time, and writes
    down the choice and the model."""
    days, _ = very_wet(out, water, places)
    rows = sample(area, water, out, list(days))
    monsoons = sorted(rows.monsoon.unique().tolist())
    tested = {}
    for name in (*KINDS, *RULES):
        by_monsoon = {}
        for monsoon in monsoons:
            test, rest = rows[rows.monsoon == monsoon], rows[rows.monsoon != monsoon]
            if name in RULES:
                if name == BEFORE and monsoon == monsoons[0]:
                    continue  # nothing came before it
                chance = test[name].to_numpy()
            else:
                chance = train(name, rest).predict_proba(test[FACTS])[:, 1]
            by_monsoon[str(monsoon)] = score(test.flooded, chance, test.stands_for)["ranking"]
            print(f"{name}, {monsoon}: {by_monsoon[str(monsoon)]:.3f}", flush=True)
        tested[name] = {"ranking": float(np.mean(list(by_monsoon.values()))), "by": by_monsoon}
    chosen = max(KINDS, key=lambda name: tested[name]["ranking"])
    choice = {
        "chosen": chosen,
        "tested": tested,
        "monsoons": monsoons,
        "passes": {str(day): round(mm, 1) for day, mm in days.items()},
        "leans_on": leans_on(chosen, rows),
    }
    folder = out / "risk"
    file = folder / "rows.parquet"
    duckdb.sql(f"COPY (SELECT * FROM rows) TO '{file}' (FORMAT parquet, COMPRESSION zstd)")
    # Radar never judged ground with trees or buildings on it, so a model that knows the land
    # cover has nothing to say there. Its twin has never heard of land cover.
    twin = train(chosen, rows, NO_COVER)
    models.save({"open": train(chosen, rows), "hidden": twin}, folder / "model.joblib")
    (folder / "choice.json").write_text(json.dumps(choice, indent=1) + "\n")
    return choice


def train(name: str, rows: pd.DataFrame, facts: list[str] = FACTS):
    estimator = KINDS[name]()
    weights = (rows.stands_for / rows.stands_for.mean()).to_numpy()
    step = "logisticregression__sample_weight" if name in list(KINDS)[:1] else "sample_weight"
    return estimator.fit(rows[facts], rows.flooded.astype("int8"), **{step: weights})


def leans_on(name: str, rows: pd.DataFrame) -> dict[str, float]:
    """How much worse the ranking gets when one fact is shuffled, on Monsoons left out."""
    rng = np.random.default_rng(1)
    lost = {}
    for monsoon in rows.monsoon.unique():
        test, model = rows[rows.monsoon == monsoon], train(name, rows[rows.monsoon != monsoon])

        def ranking(table, test=test, model=model):
            return score(test.flooded, model.predict_proba(table)[:, 1], test.stands_for)["ranking"]

        whole = ranking(test[FACTS])
        for fact in (*NO_COVER, "land_cover"):
            columns = COVERS if fact == "land_cover" else [fact]
            mixed = test[FACTS].copy()
            mixed[columns] = mixed[columns].to_numpy()[rng.permutation(len(mixed))]
            lost.setdefault(fact, []).append(whole - ranking(mixed))
    return dict(sorted(((f, float(np.mean(v))) for f, v in lost.items()), key=lambda x: -x[1]))


def sample(area: Area, water: Path, out: Path, days: list[date]) -> pd.DataFrame:
    """Random flooded and dry Cells of each Pass, with what a model and the rules may know."""
    rng = np.random.default_rng(1)
    made = summaries(out)
    monsoon = {day: made[str(day)]["monsoon"] for day in days}
    in_the_open = np.isin(_read(out / "land" / "land_cover.tif"), OPEN)
    parts = []
    for day in days:
        found = _read(out / "flood_map" / f"{day}.tif")
        for flooded, value in ((True, FLOODED), (False, DRY)):
            cells = np.flatnonzero((found == value) & in_the_open)
            kept = rng.choice(cells, min(PER_KIND, len(cells)), replace=False)
            facts = {"day": day, "monsoon": monsoon[day], "cell": kept, "flooded": flooded}
            parts.append(pd.DataFrame(facts).assign(stands_for=len(cells) / max(len(kept), 1)))
    rows = pd.concat(parts, ignore_index=True)
    for name, file in _layers(out).items():
        rows[name] = _read(file).ravel()[rows.cell]
    rows = rows.assign(**_covers(rows.land_cover))
    square = _square_of(area, water).ravel()[rows.cell]
    rows["rain_week"] = np.float32(0)
    rows[OTHERS], rows[BEFORE] = np.float32(0), np.float32(0)
    for day in days:
        its = (rows.day == day).to_numpy()
        rows.loc[its, "rain_week"] = _week(water, day)[square[its]]
    # The rules: how often each Cell flooded, in other Monsoons' very wet weeks and before.
    flooded, judged = np.zeros(len(rows)), np.zeros(len(rows))
    for day in days:
        seen = _read(out / "flood_map" / f"{day}.tif").ravel()[rows.cell]
        other = (rows.monsoon != monsoon[day]).to_numpy()
        flooded += other & (seen == FLOODED)
        judged += other & np.isin(seen, (DRY, FLOODED))
    rows[OTHERS] = (flooded / np.maximum(judged, 1)).astype("float32")
    for m in sorted(set(monsoon.values())):
        its = (rows.monsoon == m).to_numpy()
        earlier = [n for n in sorted(set(monsoon.values())) if n < m]
        rows.loc[its, BEFORE] = _share_before(out, earlier, rows.cell[its])
    rows[LOWER] = -rows.height
    return rows


def draw(area: Area, places: Places, water: Path, out: Path, database: str) -> dict:
    """Makes the map for a typical very wet week, and counts what stands on it."""
    folder = out / "risk"
    choice = json.loads((folder / "choice.json").read_text())
    model = models.load(folder / "model.joblib")
    days = [date.fromisoformat(day) for day in choice["passes"]]
    checked, wet = _checked(out, days)
    cover = _read(out / "land" / "land_cover.tif")
    hidden = covered_by(area, places.districts) & ~checked & ~wet & ~np.isin(cover, (0, 80))
    typical = np.mean([_week(water, day) for day in days], axis=0)
    chance = np.full(cover.shape, NO_CHANCE, "uint16")
    square = _square_of(area, water)
    for ground, which, facts in ((checked, "open", FACTS), (hidden, "hidden", NO_COVER)):
        for _, place, _, _ in area.blocks(0):
            its = ground[place]
            if not its.any():
                continue
            table = {name: _read(f, place)[its] for name, f in _layers(out).items()}
            table |= _covers(table["land_cover"]) | {"rain_week": typical[square[place][its]]}
            said = model[which].predict_proba(pd.DataFrame(table)[facts])[:, 1]
            chance[place][its] = np.round(said * FINEST).astype("uint16")
    raster.write(area, folder / "chance.tif", chance, NO_CHANCE)

    limits = _limits(np.bincount(chance[checked], minlength=FINEST + 1))
    levels = np.zeros(chance.shape, "uint8")
    there = chance != NO_CHANCE
    levels[there] = LOW
    for level in (MODERATE, HIGH):
        levels[there & (chance >= limits[level])] = level
    levels[hidden] += UNCHECKED
    raster.write(area, folder / "levels.tif", levels, nodata=0)

    stands = {}
    for name, lowest in (("high", HIGH), ("at_least_moderate", MODERATE)):
        on_checked = checked & (levels >= lowest)
        parts = {"checked": on_checked, "all": on_checked | (levels >= UNCHECKED + lowest)}
        stands[name] = {
            part: reached(area, mask, places, name, folder / "stands" / part, database)
            for part, mask in parts.items()
        }
    count = np.bincount(levels.ravel(), minlength=UNCHECKED + HIGH + 1)
    names = {"low": LOW, "moderate": MODERATE, "high": HIGH}
    return {
        "chosen": choice["chosen"],
        "monsoons": choice["monsoons"],
        "passes": choice["passes"],
        "limits": {name: limits[names[name]] / FINEST for name in ("high", "moderate")},
        "hectares": {
            "checked": {name: _hectares(count[n]) for name, n in names.items()},
            "unchecked": {name: _hectares(count[UNCHECKED + n]) for name, n in names.items()},
            "high_on_rice_land": _hectares(((levels == HIGH) & (cover == RICE)).sum()),
        },
        "stands": stands,
    }


def _limits(count: np.ndarray) -> dict[int, int]:
    """The chances from which ground is High and Moderate, so that each has its share."""
    at_least = count[::-1].cumsum()[::-1] / count.sum()  # share of the ground at or above
    wanted = {HIGH: SHARES[HIGH], MODERATE: SHARES[HIGH] + SHARES[MODERATE]}
    return {level: int(np.argmin(abs(at_least - share))) for level, share in wanted.items()}


def _checked(out: Path, days: list[date]) -> tuple[np.ndarray, np.ndarray]:
    """The Cells radar could judge on any of these days, and those that are always water."""
    in_the_open = np.isin(_read(out / "land" / "land_cover.tif"), OPEN)
    judged, wet = np.zeros(in_the_open.shape, bool), np.zeros(in_the_open.shape, bool)
    for day in days:
        found = _read(out / "flood_map" / f"{day}.tif")
        judged |= (found == DRY) | (found == FLOODED)
        wet |= found == PERMANENT_WATER
    return judged & in_the_open & ~wet, wet


def _layers(out: Path) -> dict[str, Path]:
    land = {name: out / "land" / f"{name}.tif" for name in ("river_metres", "land_cover")}
    return land | {name: out / "risk" / f"{name}.tif" for name in SHAPE}


def _covers(codes) -> dict[str, np.ndarray]:
    return {f"cover_{code}": np.asarray(codes == code, "float32") for code in OPEN}


def _share_before(out: Path, monsoons: list[int], cells) -> np.ndarray:
    judged, flooded = np.zeros(len(cells)), np.zeros(len(cells))
    for monsoon in monsoons:
        judged += _read(out / "counts" / f"{monsoon}-judged.tif").ravel()[cells]
        flooded += _read(out / "counts" / f"{monsoon}-flooded.tif").ravel()[cells]
    return (flooded / np.maximum(judged, 1)).astype("float32")


def _grid(water: Path) -> tuple[np.ndarray, np.ndarray, float]:
    """West and south edges of the rain map's squares, and their size, in degrees."""
    found = np.array(rain.squares(water))
    size = float(np.median(found[:, 2] - found[:, 0]))
    west, south = (np.arange(v.min(), v.max() + size / 2, size) for v in (found[:, 0], found[:, 1]))
    return west, south, size


def _square_of(area: Area, water: Path) -> np.ndarray:
    """The number of the rain square each Cell lies in."""
    west, south, size = _grid(water)
    numbers = np.arange(len(west) * len(south), dtype="int32").reshape(len(south), len(west))
    found = np.zeros((area.height, area.width), "int32")
    reproject(
        np.pad(numbers, 1, mode="edge")[::-1],  # north is up
        found,
        src_transform=Affine(size, 0, west[0] - size, 0, -size, south[-1] + 2 * size),
        src_crs="EPSG:4326",
        dst_transform=area.transform,
        dst_crs=area.crs,
        resampling=Resampling.nearest,
    )
    return found


def _week(water: Path, day: date) -> np.ndarray:
    """The rain of the week before, for each numbered square. The sea takes its neighbour's."""
    west, south, size = _grid(water)
    grid = np.full((len(south), len(west)), np.nan, "float32")
    for (w, s), mm in rain.week_by_square(day, water).items():
        grid[round((s - south[0]) / size), round((w - west[0]) / size)] = mm
    if np.isnan(grid).any():
        nearest = ndimage.distance_transform_edt(
            np.isnan(grid), return_distances=False, return_indices=True
        )
        grid = grid[tuple(nearest)]
    return grid.ravel()


def _read(file: Path, place: tuple[slice, slice] | None = None) -> np.ndarray:
    with rasterio.open(file) as f:
        return f.read(1, window=place and tuple((s.start, s.stop) for s in place))


def _hectares(cells) -> float:
    return round(int(cells) * CELL**2 / 10_000, 2)
