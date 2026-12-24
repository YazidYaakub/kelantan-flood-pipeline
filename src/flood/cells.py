"""Matches every judged Cell with facts about its place and the rain before the Pass.

This is the one heavy step, so it runs on Spark with Sedona. A Cell is known by its
row and column in the Area.
"""

import os
import urllib.request
from pathlib import Path

from pyspark.sql import DataFrame, SparkSession
from pyspark.sql import functions as F
from sedona.spark import SedonaContext

from flood.area import CELL, Area
from flood.pipeline import summaries
from flood.reached import Places

MAVEN = "https://repo1.maven.org/maven2"
JARS = (
    "org/apache/sedona/sedona-spark-shaded-4.1_2.13/1.9.1/sedona-spark-shaded-4.1_2.13-1.9.1.jar",
    "org/datasyslab/geotools-wrapper/1.9.1-33.5/geotools-wrapper-1.9.1-33.5.jar",
)
JAR_FOLDER = Path(os.environ.get("JAR_FOLDER", "data/jars"))
TILE = 256
FAR = 5_000  # metres: beyond this the exact distance to a river says little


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
            urllib.request.urlretrieve(f"{MAVEN}/{jar}", part)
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
        .config("spark.sql.session.timeZone", "UTC")
        .config("spark.sql.sources.partitionOverwriteMode", "dynamic")
        .config("spark.ui.enabled", "false")
        .getOrCreate()
    )
    spark.sparkContext.setLogLevel("ERROR")
    return spark


def build(area: Area, places: Places, rain: Path, out: Path) -> dict[str, int]:
    """Writes one folder of rows per Pass. Returns how many rows each has."""
    spark = session()
    whole = [day for day, p in summaries(out).items() if not p["partial"]]
    judged = (
        pixels(spark, area, [out / "flood_map" / f"{day}.tif" for day in whole], "seen")
        .where("seen IN (0, 1)")
        .select(
            F.to_date(F.regexp_extract("file", r"(\d{4}-\d\d-\d\d)\.tif", 1)).alias("day"),
            "row",
            "col",
            (F.col("seen") == 1).alias("flooded"),
        )
    )
    # Facts about a place do not change between Passes, so they are worked out once.
    place = facts(spark, area, places, rain, judged.select("row", "col").distinct(), out)
    place.write.mode("overwrite").parquet(str(out / "places"))
    place = spark.read.parquet(str(out / "places"))
    rows = judged.join(place, ["row", "col"]).join(
        F.broadcast(rain_before(spark, rain, judged.select("day").distinct())),
        ["day", "square"],
        "left",
    )
    rows.drop("square").write.mode("overwrite").partitionBy("day").parquet(str(out / "cells"))
    counted = spark.read.parquet(str(out / "cells")).groupBy("day").count().orderBy("day")
    return {str(r["day"]): r["count"] for r in counted.collect()}


def pixels(spark, area: Area, files: list[Path], name: str) -> DataFrame:
    """A raster as rows: file, row, col, value."""
    tiles = (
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
            F.expr("RS_BandAsArray(rast, 1)").alias("values"),
        )
    )
    return tiles.select("*", F.posexplode("values").alias("n", "value")).select(
        "file",
        F.expr("r0 + n DIV width").cast("int").alias("row"),
        F.expr("c0 + n % width").cast("int").alias("col"),
        F.col("value").cast("float").alias(name),
    )


def facts(spark, area: Area, places: Places, rain: Path, judged: DataFrame, out: Path) -> DataFrame:
    crs = area.crs
    cells = judged
    for name in ("height", "slope", "land_cover"):
        values = pixels(spark, area, [out / "land" / f"{name}.tif"], name).drop("file")
        cells = cells.join(values, ["row", "col"])
    x, y = f"{area.left} + (col + 0.5) * {CELL}", f"{area.top} - (row + 0.5) * {CELL}"
    cells = cells.withColumn("land_cover", F.col("land_cover").cast("int")).withColumn(
        "spot", F.expr(f"ST_Point({x}, {y})")
    )

    def shapes(file: str) -> DataFrame:
        return (
            spark.read.format("geoparquet")
            .load(file)
            .withColumn("shape", F.expr(f"ST_Transform(geometry, 'OGC:CRS84', '{crs}')"))
        )

    districts = shapes(places.districts).select(
        F.col("name").alias("district"), F.expr("ST_SubDivideExplode(shape, 64)").alias("shape")
    )
    inside = F.expr("ST_Covers(shape, spot)")
    cells = cells.join(F.broadcast(districts), inside, "left").drop("shape")

    first_day = min(rain.glob("*.parquet"))
    squares = spark.read.parquet(str(first_day)).select(
        square_name().alias("square"),
        F.expr("ST_PolygonFromEnvelope(west, south, east, north)").alias("shape"),
    )
    squares = squares.withColumn("shape", F.expr(f"ST_Transform(shape, 'OGC:CRS84', '{crs}')"))
    cells = cells.join(F.broadcast(squares), inside, "left").drop("shape")

    # Rivers near each block of Cells, so a Cell is measured against a few of them, not all.
    rivers = shapes(places.rivers).where("class IN ('river', 'canal')")
    rivers = rivers.select(F.expr("ST_SubDivideExplode(shape, 32)").alias("river"))
    cells = cells.withColumn("block_row", F.expr(f"row DIV {TILE}")).withColumn(
        "block_col", F.expr(f"col DIV {TILE}")
    )
    side = TILE * CELL
    blocks = cells.select("block_row", "block_col").distinct()
    blocks = blocks.withColumn(
        "block",
        F.expr(
            f"""ST_PolygonFromEnvelope({area.left} + block_col * {side}D,
            {area.top} - (block_row + 1) * {side}D, {area.left} + (block_col + 1) * {side}D,
            {area.top} - block_row * {side}D)"""
        ),
    )
    near = (
        blocks.join(F.broadcast(rivers), F.expr(f"ST_DWithin(block, river, {FAR}D)"))
        .groupBy("block_row", "block_col")
        .agg(F.expr("ST_Collect_Agg(river)").alias("rivers"))
    )
    cells = cells.join(F.broadcast(near), ["block_row", "block_col"], "left")
    metres = F.expr(f"CAST(LEAST(COALESCE(ST_Distance(spot, rivers), {FAR}), {FAR}) AS FLOAT)")
    return (
        cells.withColumn("river_metres", metres)
        .drop("rivers", "block_row", "block_col", "spot")
        .dropDuplicates(["row", "col"])  # a Cell exactly on a border touches both sides
    )


def square_name():
    return F.format_string("%.3f %.3f", "west", "south")


def rain_before(spark, rain: Path, passes: DataFrame) -> DataFrame:
    """Rain in the 3 and 30 days before a Pass. The day of the Pass itself never counts."""
    fallen = spark.read.parquet(str(rain)).select(
        F.col("day").alias("rain_day"), square_name().alias("square"), "mm"
    )
    ago = F.datediff("day", "rain_day")
    return (
        fallen.join(F.broadcast(passes), (ago >= 1) & (ago <= 30))
        .groupBy("day", "square")
        .agg(
            F.sum(F.when(ago <= 3, F.col("mm")).otherwise(0)).cast("float").alias("rain_3_days"),
            F.sum("mm").cast("float").alias("rain_30_days"),
            F.countDistinct("rain_day").alias("days"),
        )
        .where("days = 30")  # a gap would look like a dry spell
        .drop("days")
    )
