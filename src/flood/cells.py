"""Matches Cells with what was known about them some days before a target day.

This is the one heavy step, so it runs on Spark with Sedona. The rows a model learns from and
the rows a Forecast is made from come out of the same code, so they cannot drift apart.

The issue day is the target day minus the lead. Nothing that happened on the issue day or later
goes into a row, except the rain that was forecast by then. A Cell is known by its row and
column in the Area.
"""

import hashlib
import json
import os
import urllib.request
from dataclasses import dataclass
from datetime import date, timedelta
from functools import partial
from pathlib import Path

import numpy as np
import rasterio
from pyspark.sql import DataFrame, Observation, SparkSession, Window
from pyspark.sql import functions as F
from sedona.spark import SedonaContext

from flood import history, rain_ahead
from flood.area import CELL, Area
from flood.known import LAND
from flood.pipeline import summaries
from flood.rain import BACKUP, LONGEST, patiently
from flood.rain import squares as rain_squares
from flood.rain_ahead import LEADS
from flood.reached import Places
from flood.run import DRY, FLOODED, HIDDEN
from flood.season import monsoon_of

MAVEN = "https://repo1.maven.org/maven2"
JARS = (
    "org/apache/sedona/sedona-spark-shaded-4.1_2.13/1.9.1/sedona-spark-shaded-4.1_2.13-1.9.1.jar",
    "org/datasyslab/geotools-wrapper/1.9.1-33.5/geotools-wrapper-1.9.1-33.5.jar",
)
JAR_FOLDER = Path(os.environ.get("JAR_FOLDER", "data/jars"))
TILE = 256
PER_KIND = 5_000  # Cells kept of each Pass, flooded and dry
HASHES = 2**63
# Under trees and roofs radar can sometimes see a flood, but it can never tell that there is none.
# A model would learn that this ground is always flooded, so nothing is learned or said about it.
IN_THE_OPEN = f"land_cover NOT IN {HIDDEN}"


@dataclass(frozen=True)
class Target:
    """A day to say something about, and the last Pass that was known on its issue day."""

    day: date
    lead: int
    last: date | None

    @property
    def issue(self) -> date:
        return self.day - timedelta(self.lead)


def jars() -> str:
    """Sedona's files, downloaded once.

    Spark 4.1 ships part of the same geometry library as Sedona, and the two only work
    together when loaded side by side. Spark's own package download does not do that.
    """
    JAR_FOLDER.mkdir(parents=True, exist_ok=True)
    files = []
    for jar in JARS:
        file = (JAR_FOLDER / jar.rsplit("/", 1)[-1]).resolve()
        if not file.exists():
            part = file.with_suffix(".part")
            patiently(partial(urllib.request.urlretrieve, f"{MAVEN}/{jar}", part))
            part.rename(file)
        files.append(str(file))
    return ":".join(files)


def session() -> SparkSession:
    beside = jars()
    spark = SedonaContext.create(
        SedonaContext.builder()
        .appName("kelantan-flood")
        .master(os.environ.get("SPARK_MASTER", "local[*]"))
        .config("spark.driver.memory", os.environ.get("SPARK_MEMORY", "5g"))
        .config("spark.driver.extraClassPath", beside)
        .config("spark.executor.extraClassPath", beside)
        .config("spark.sql.shuffle.partitions", os.environ.get("SPARK_PARTITIONS", "32"))
        # Spark would judge an image by its small compressed file, and then try to hold all of it
        # in memory. The tables that really are small are marked with F.broadcast.
        .config("spark.sql.autoBroadcastJoinThreshold", "-1")
        .config("spark.sql.session.timeZone", "UTC")
        .config("spark.sql.sources.partitionOverwriteMode", "dynamic")
        .config("spark.ui.enabled", "false")
        .getOrCreate()
    )
    spark.sparkContext.setLogLevel("ERROR")
    return spark


def targets(days: list[date], known: list[date]) -> list[Target]:
    """Every lead for each day. `known` are the whole Passes there are, of any Monsoon."""
    found = []
    for day in days:
        for lead in LEADS:
            issue = day - timedelta(lead)
            before = [d for d in known if d < issue and monsoon_of(d) == monsoon_of(day)]
            found.append(Target(day, lead, max(before, default=None)))
    return found


def whole_passes(out: Path) -> list[date]:
    return [date.fromisoformat(d) for d, p in summaries(out).items() if not p["partial"]]


def match(area: Area, places: Places, rain: Path, out: Path, monsoon: int) -> list[str]:
    """Samples the Passes of a Monsoon that are new, or whose sources changed. Returns their days.

    As many dry Cells as flooded ones are kept of each Pass. `stands_for` says how many Cells
    each one stands for, so the true share of flooded ground in the open is not lost.
    """
    known = whole_passes(out)
    days = [d for d in known if monsoon_of(d) == monsoon]
    codes = {day: _made_from(day, known, rain, out) for day in days}
    stale = [day for day in days if _code_of(day, out) != codes[day]]
    if not stale:
        return []
    spark = session()
    judged = _judged(spark, area, out, targets(stale, known))
    counts = {day: _cells_in_the_open(day, out) for day in stale}
    share = spark.createDataFrame(
        [
            (str(day), value, min(1.0, PER_KIND / max(1, n)))
            for day, by_value in counts.items()
            for value, n in by_value.items()
        ],
        "day STRING, value TINYINT, share DOUBLE",
    )
    seen = Observation("judged")
    judged = judged.observe(
        seen,
        *(
            F.count(F.when((F.col("day") == str(day)) & (F.col("value") == value), 1)).alias(
                f"{day} {value}"
            )
            for day in stale
            for value in (0, 1)
        ),
    )
    # A hash of the place and the day picks the same Cells every time, evenly over the map.
    lot = F.expr(f"(xxhash64(row, col, day) & {HASHES - 1}) / {HASHES}D")
    kept = (
        judged.where(IN_THE_OPEN)
        .join(F.broadcast(share), ["day", "value"])
        .where(lot < F.col("share"))
        .withColumn("stands_for", (1 / F.col("share")).cast("float"))
        .withColumn("flooded", F.col("value") == 1)
        .drop("value", "share")
    )
    rows = _with_place_and_rain(spark, area, places, rain, kept, targets(stale, known))
    rows.repartition("day").sortWithinPartitions("row", "col", "lead").write.mode(
        "overwrite"
    ).partitionBy("day").parquet(str(out / "samples"))
    found = seen.get
    for day in stale:
        file = out / "matched" / f"{day}.json"
        file.parent.mkdir(parents=True, exist_ok=True)
        made = {
            "made_from": codes[day],
            "map": summaries(out)[str(day)]["made_from"],
            "dry": found[f"{day} 0"],
            "flooded": found[f"{day} 1"],
        }
        file.write_text(json.dumps(made) + "\n")
    return [str(day) for day in stale]


def everywhere(area: Area, places: Places, rain: Path, out: Path, issue: date) -> DataFrame:
    """A row for each lead and each Cell in the open that radar has ever been able to judge."""
    spark = session()
    known = whole_passes(out)
    wanted = [
        next(t for t in targets([issue + timedelta(lead)], known) if t.lead == lead)
        for lead in LEADS
    ]
    cells = _layers(spark, area, out, wanted, [])
    cells = cells.where(IN_THE_OPEN)
    cells = cells.where("history IS NOT NULL OR exists(state, v -> v IN (0, 1))")
    cells = cells.crossJoin(
        F.broadcast(spark.createDataFrame([(str(t.day),) for t in wanted], "day STRING"))
    )
    return _with_place_and_rain(spark, area, places, rain, cells, wanted)


def _cells_in_the_open(day: date, out: Path) -> dict[int, int]:
    """How many dry and flooded Cells there are to choose from."""
    with rasterio.open(out / "flood_map" / f"{day}.tif") as f:
        found = f.read(1)
    with rasterio.open(out / "land" / "land_cover.tif") as f:
        found = found[~np.isin(f.read(1), HIDDEN)]
    return {value: int((found == value).sum()) for value in (DRY, FLOODED)}


def _code_of(day: date, out: Path) -> str | None:
    file = out / "matched" / f"{day}.json"
    return json.loads(file.read_text())["made_from"] if file.exists() else None


def _made_from(day: date, known: list[date], rain: Path, out: Path) -> str:
    """A short code for everything a Pass's sample is made from."""
    made = summaries(out)
    wanted = targets([day], known)
    before = [t.issue - timedelta(n) for t in wanted for n in range(1, LONGEST + 1)]
    parts = [
        made[str(day)]["made_from"],
        *(made[str(t.last)]["made_from"] if t.last else "none" for t in wanted),
        *sorted({f.name for d in before for f in rain.glob(f"{d}.*.parquet")}),
        *(str(rain_ahead.file_of(t.issue, rain).exists()) for t in wanted),
        *(
            made[str(d)]["made_from"]
            for d in known
            if monsoon_of(d) < monsoon_of(day)  # the history
        ),
        *(Path(f).read_text() for f in (__file__, history.__file__)),
    ]
    return hashlib.sha256("\n".join(parts).encode()).hexdigest()[:16]


def _layers(spark, area: Area, out: Path, wanted: list[Target], days: list[date]) -> DataFrame:
    """One row per Cell: the ground, the history, and in arrays what each Pass saw.

    Images are cut into tiles, and tiles of the same place are brought together before they
    are unpacked. That way billions of Cells never have to be moved or sorted.
    """
    monsoon = monsoon_of(wanted[0].day)
    last = sorted({t.last for t in wanted if t.last})
    land = {name: (out / "land" / f"{name}.tif", kind) for name, kind in LAND.items()}
    land["history"] = (out / "history" / f"{monsoon}.tif", "tinyint")
    joined = None
    for name, (file, kind) in land.items():
        layer = tiles(spark, area, [file], kind).withColumnRenamed("values", name)
        if joined is None:
            joined = layer.select("r0", "c0", "width", name)
        else:
            joined = joined.join(layer.select("r0", "c0", name), ["r0", "c0"])
    folders = {
        "flood_map": (sorted({*days, *last}), "tinyint"),
        "nearby": (last, "tinyint"),
        "signal": (last, "smallint"),
    }
    named = {}  # one column per image
    for folder, (needed, kind) in folders.items():
        if not needed:
            continue
        files = [out / folder / f"{d}.tif" for d in needed]
        by_day = (
            tiles(spark, area, files, kind)
            .groupBy("r0", "c0")
            .agg(F.map_from_entries(F.collect_list(F.struct("file", "values"))).alias(folder))
        )
        joined = joined.join(by_day, ["r0", "c0"])
        named |= {
            f"{folder}_{d:%Y%m%d}": F.expr(f"{folder}['{d}.tif']").alias(f"{folder}_{d:%Y%m%d}")
            for d in needed
        }
    zipped = joined.select("r0", "c0", "width", *land, *named.values())
    cells = zipped.select(
        "r0", "c0", "width", F.posexplode(F.arrays_zip(*land, *named)).alias("n", "cell")
    )

    def by_pass(folder: str, of: list[date]):
        found = [F.col(f"cell.{folder}_{d:%Y%m%d}") for d in of]
        return F.array(*found) if found else F.expr("CAST(array() AS ARRAY<SMALLINT>)")

    return cells.select(
        F.expr("r0 + n DIV width").cast("int").alias("row"),
        F.expr("c0 + n % width").cast("int").alias("col"),
        *(F.col(f"cell.{name}").alias(name) for name in LAND),
        F.expr("if(cell.history < 0, NULL, cell.history)").alias("history"),
        by_pass("flood_map", days).alias("found"),
        by_pass("flood_map", last).alias("state"),
        *(by_pass(folder, last).alias(folder) for folder in ("nearby", "signal")),
    )


def _judged(spark, area: Area, out: Path, wanted: list[Target]) -> DataFrame:
    """One row for each Cell and Pass where radar could tell flooded from dry."""
    days = sorted({t.day for t in wanted})
    cells = _layers(spark, area, out, wanted, days).where("exists(found, v -> v IN (0, 1))")
    dates = ", ".join(f"'{day}'" for day in days)
    return (
        cells.select("*", F.posexplode("found").alias("number", "value"))
        .where("value IN (0, 1)")
        .withColumn("day", F.expr(f"array({dates})[number]"))
        .drop("found", "number")
    )


def _with_place_and_rain(
    spark, area: Area, places: Places, rain: Path, cells: DataFrame, wanted: list[Target]
) -> DataFrame:
    """Adds the district, the last Pass before each issue day, and the rain."""
    last = sorted({t.last for t in wanted if t.last})
    leads = spark.createDataFrame(
        [
            (
                str(t.day),
                t.lead,
                t.issue,
                last.index(t.last) if t.last else None,
                (t.issue - t.last).days if t.last else None,
            )
            for t in wanted
        ],
        "day STRING, lead INT, issue_day DATE, number INT, last_days_ago INT",
    )
    cells = located(spark, area, places, rain, cells)
    cells = cells.join(F.broadcast(leads), "day")
    cells = cells.select(
        "*",
        # Unknown stays empty, as it is not the same as dry.
        F.expr("if(state[number] IN (0, 1), state[number], NULL)").alias("last_flooded"),
        F.expr("if(nearby[number] < 0, NULL, nearby[number])").alias("last_nearby"),
        F.expr("if(signal[number] = -32768, NULL, signal[number] / 10)")
        .cast("float")
        .alias("last_signal"),
    ).drop("state", "nearby", "signal", "found", "number")
    fallen = rain_before(spark, rain, leads.select("issue_day").distinct())
    ahead = rain_to_come(spark, rain, {t.issue for t in wanted})
    cells = cells.join(F.broadcast(fallen), ["issue_day", "square"], "left")
    return cells.join(F.broadcast(ahead), ["issue_day", "lead", "square"], "left").drop("square")


def tiles(spark, area: Area, files: list[Path], kind: str) -> DataFrame:
    """An image cut into squares: where each one starts, and its values row by row."""
    # 255, unknown, does not fit in a tinyint and becomes -1.
    value = "if(v = 255, -1, v)" if kind == "tinyint" else "v"
    return (
        spark.read.format("raster")
        .option("retile", "true")
        .option("tileWidth", TILE)
        .option("tileHeight", TILE)
        .load([str(f) for f in files])
        .select(
            F.col("name").alias("file"),
            F.expr(f"CAST(ROUND((RS_UpperLeftX(rast) - {area.left}) / {CELL}) AS INT)").alias("c0"),
            F.expr(f"CAST(ROUND(({area.top} - RS_UpperLeftY(rast)) / {CELL}) AS INT)").alias("r0"),
            F.expr("RS_Width(rast)").alias("width"),
            F.expr(f"transform(RS_BandAsArray(rast, 1), v -> CAST({value} AS {kind}))").alias(
                "values"
            ),
        )
    )


def located(spark, area: Area, places: Places, rain: Path, cells: DataFrame) -> DataFrame:
    """Adds the district, and the square of the rainfall map, that each Cell lies in."""
    x, y = f"{area.left} + (col + 0.5) * {CELL}", f"{area.top} - (row + 0.5) * {CELL}"
    cells = cells.withColumn("spot", F.expr(f"ST_Point({x}, {y})"))
    to_grid = f"'OGC:CRS84', '{area.crs}'"
    districts = (
        spark.read.format("geoparquet")
        .load(places.districts)
        .select(
            F.col("name").alias("district"),
            F.expr(f"ST_SubDivideExplode(ST_Transform(geometry, {to_grid}), 64)").alias("shape"),
        )
    )
    grid = spark.createDataFrame(
        rain_squares(rain), "west DOUBLE, south DOUBLE, east DOUBLE, north DOUBLE"
    )
    squares = grid.select(
        square_name().alias("square"),
        F.expr(f"ST_Transform(ST_PolygonFromEnvelope(west, south, east, north), {to_grid})").alias(
            "shape"
        ),
    )
    # Half-open edges, so a Cell exactly on a border belongs to one side only.
    for shapes in (districts, squares):
        inside = F.expr("ST_Intersects(shape, ST_Translate(spot, 0.01D, 0.01D))")
        cells = cells.join(F.broadcast(shapes), inside, "left").drop("shape")
    return cells.drop("spot")


def square_name():
    return F.format_string("%.3f %.3f", "west", "south")


def rain_before(spark, rain: Path, issues: DataFrame) -> DataFrame:
    """Rain in the 3 and 30 days before an issue day, on a square and over the whole state."""
    fallen = spark.read.parquet(str(rain / "*.parquet")).select(
        F.col("day").alias("rain_day"),
        square_name().alias("square"),
        "mm",
        F.input_file_name().endswith(BACKUP).alias("backup"),
    )
    ago = F.datediff("issue_day", "rain_day")
    found = (
        fallen.join(F.broadcast(issues), (ago >= 1) & (ago <= LONGEST))
        .groupBy("issue_day", "square")
        .agg(
            F.sum(F.when(ago <= 3, F.col("mm")).otherwise(0)).cast("float").alias("rain_3_days"),
            F.sum("mm").cast("float").alias("rain_30_days"),
            F.countDistinct("rain_day").alias("days"),
            F.max("backup").alias("backup_rain"),
        )
        .where(f"days = {LONGEST}")  # a gap would look like a dry spell
        .drop("days")
    )
    over = Window.partitionBy("issue_day")
    return found.withColumn("state_rain_3_days", F.avg("rain_3_days").over(over).cast("float"))


def rain_to_come(spark, rain: Path, issues: set[date]) -> DataFrame:
    """The rain forecast on each issue day, up to and including the target day."""
    files = [str(f) for d in sorted(issues) if (f := rain_ahead.file_of(d, rain)).exists()]
    columns = "issue_day DATE, lead INT, square STRING, rain_ahead FLOAT, ahead_kind STRING"
    if not files:
        return spark.createDataFrame([], f"{columns}, state_rain_ahead FLOAT")
    over = Window.partitionBy("issue_day", "lead")
    return spark.read.parquet(*files).select(
        "issue_day",
        "lead",
        square_name().alias("square"),
        F.col("mm").cast("float").alias("rain_ahead"),
        F.col("kind").alias("ahead_kind"),
        F.avg("mm").over(over).cast("float").alias("state_rain_ahead"),
    )
