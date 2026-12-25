"""Matches every judged Cell with facts about its place and the rain before the Pass.

This is the one heavy step, so it runs on Spark with Sedona. A Cell is known by its
row and column in the Area.
"""

import os
import urllib.request
from functools import partial
from pathlib import Path

from pyspark.sql import DataFrame, SparkSession
from pyspark.sql import functions as F
from sedona.spark import SedonaContext

from flood.area import CELL, Area
from flood.pipeline import summaries
from flood.rain import BACKUP, patiently
from flood.reached import Places

MAVEN = "https://repo1.maven.org/maven2"
JARS = (
    "org/apache/sedona/sedona-spark-shaded-4.1_2.13/1.9.1/sedona-spark-shaded-4.1_2.13-1.9.1.jar",
    "org/datasyslab/geotools-wrapper/1.9.1-33.5/geotools-wrapper-1.9.1-33.5.jar",
)
JAR_FOLDER = Path(os.environ.get("JAR_FOLDER", "data/jars"))
TILE = 256
DAY = r"(\d{4}-\d\d-\d\d)\.tif"
LAND = {"height": "float", "slope": "float", "river_metres": "float", "land_cover": "int"}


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


def build(area: Area, places: Places, rain: Path, out: Path) -> dict[str, int]:
    """Writes one folder of rows per Pass. Returns how many rows each has.

    Images are cut into tiles, and tiles of the same place are brought together before they
    are unpacked. That way billions of Cells never have to be moved or sorted.
    """
    spark = session()
    days = [day for day, p in summaries(out).items() if not p["partial"]]
    maps = tiles(spark, area, [out / "flood_map" / f"{day}.tif" for day in days], "tinyint").where(
        "exists(values, v -> v IN (0, 1))"  # tiles of sea or of a neighbour's land
    )
    maps = maps.groupBy("r0", "c0", "width").agg(
        F.map_from_entries(
            F.collect_list(F.struct(F.regexp_extract("file", DAY, 1), "values"))
        ).alias("seen")
    )
    for name, kind in LAND.items():
        layer = tiles(spark, area, [out / "land" / f"{name}.tif"], kind)
        maps = maps.join(layer.select("r0", "c0", F.col("values").alias(name)), ["r0", "c0"])

    # One column per Pass. A tile a Pass did not see is all unknown.
    nothing = f"transform({next(iter(LAND))}, v -> CAST(-1 AS TINYINT))"
    seen = [
        F.expr(f"coalesce(seen['{day}'], {nothing})").alias(f"pass_{n}")
        for n, day in enumerate(days)
    ]
    zipped = maps.select("r0", "c0", "width", *LAND, *seen)
    columns = [*LAND, *(f"pass_{n}" for n in range(len(days)))]
    cells = zipped.select(
        "r0", "c0", "width", F.posexplode(F.arrays_zip(*columns)).alias("n", "cell")
    ).select(
        F.expr("r0 + n DIV width").cast("int").alias("row"),
        F.expr("c0 + n % width").cast("int").alias("col"),
        *(F.col(f"cell.{name}").alias(name) for name in LAND),
        F.array(*(F.col(f"cell.pass_{n}") for n in range(len(days)))).alias("passes"),
    )
    cells = cells.where("exists(passes, v -> v IN (0, 1))")
    cells = located(spark, area, places, rain, cells)

    dates = ", ".join(f"DATE'{day}'" for day in days)
    rows = (
        cells.select("*", F.posexplode("passes").alias("number", "value"))
        .where("value IN (0, 1)")
        .withColumn("day", F.expr(f"array({dates})[number]"))
        .withColumn("flooded", F.col("value") == 1)
        .drop("passes", "number", "value")
    )
    fallen = rain_before(spark, rain, spark.createDataFrame([(d,) for d in days], "day STRING"))
    rows = rows.join(F.broadcast(fallen), ["day", "square"], "left").drop("square")
    rows.write.mode("overwrite").partitionBy("day").parquet(str(out / "cells"))
    counted = spark.read.parquet(str(out / "cells")).groupBy("day").count().orderBy("day")
    return {str(r["day"]): r["count"] for r in counted.collect()}


def tiles(spark, area: Area, files: list[Path], kind: str) -> DataFrame:
    """An image cut into squares: where each one starts, and its values row by row."""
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
            # 255, unknown, does not fit in a tinyint and becomes -1.
            F.expr(
                f"transform(RS_BandAsArray(rast, 1), v -> CAST(if(v = 255, -1, v) AS {kind}))"
            ).alias("values"),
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
    squares = spark.read.parquet(str(min(rain.glob("*.parquet")))).select(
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


def rain_before(spark, rain: Path, passes: DataFrame) -> DataFrame:
    """Rain in the 3 and 30 days before a Pass. The day of the Pass itself never counts."""
    fallen = spark.read.parquet(str(rain)).select(
        F.col("day").alias("rain_day"),
        square_name().alias("square"),
        "mm",
        F.input_file_name().endswith(BACKUP).alias("backup"),
    )
    passes = passes.select(F.to_date("day").alias("day"))
    ago = F.datediff("day", "rain_day")
    return (
        fallen.join(F.broadcast(passes), (ago >= 1) & (ago <= 30))
        .groupBy("day", "square")
        .agg(
            F.sum(F.when(ago <= 3, F.col("mm")).otherwise(0)).cast("float").alias("rain_3_days"),
            F.sum("mm").cast("float").alias("rain_30_days"),
            F.countDistinct("rain_day").alias("days"),
            F.max("backup").alias("backup_rain"),
        )
        .where("days = 30")  # a gap would look like a dry spell
        .drop("days")
    )
