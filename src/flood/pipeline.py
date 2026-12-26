"""Keeps the Flood maps of an Area up to date with the images available."""

import hashlib
import json
from dataclasses import replace
from datetime import date
from pathlib import Path

from flood import raster, reached, season
from flood import run as mapping
from flood.area import Area
from flood.run import Image, Inputs, images_for
from flood.season import DRY_SEASON

# Any change to these files, even one that changes no map, means every map is made again.
RULES = (mapping, raster, reached, season)


def refresh(area: Area, inputs: Inputs, out: Path, database: str) -> list[str]:
    """Maps the Passes that are new or whose images or rules changed. Returns their days."""
    return [
        str(day) for day in passes(inputs.images) if refresh_pass(area, inputs, day, out, database)
    ]


def refresh_pass(area: Area, inputs: Inputs, day: date, out: Path, database: str) -> bool:
    inputs = replace(inputs, images=newest(inputs.images))
    made_from = fingerprint(area, inputs, day)
    file = out / "passes" / f"{day}.json"
    if file.exists() and json.loads(file.read_text())["made_from"] == made_from:
        return False
    print(f"mapping {day}", flush=True)
    summary = mapping.run(area, inputs, day, out, database)
    made = {**summary, "made_from": made_from, "sources": sources(inputs.images, day)}
    file.parent.mkdir(parents=True, exist_ok=True)
    part = file.with_suffix(".part")  # written last and in one go, so a crash means "not done"
    part.write_text(json.dumps(made, indent=2) + "\n")
    part.rename(file)
    return True


def passes(images: list[Image]) -> list[date]:
    return sorted({i.day for i in images if i.day.month not in DRY_SEASON})


def outdated(images: list[Image], out: Path) -> list[date]:
    """The Passes that are new, or whose images or rules changed. Needs no image files."""
    made, images = summaries(out), newest(images)
    return [
        day
        for day in passes(images)
        if made.get(str(day), {}).get("sources") != sources(images, day)
    ]


def sources(images: list[Image], day: date) -> str:
    """A short code for the images and rules a Flood map is made from."""
    after, dry = images_for(images, day)
    return _code([f"{i.name} {i.version}" for i in after + dry] + _rules())


def summaries(out: Path) -> dict[str, dict]:
    return {f.stem: json.loads(f.read_text()) for f in sorted((out / "passes").glob("*.json"))}


def newest(images: list[Image]) -> list[Image]:
    """Each image once, in its latest correction."""
    return list(
        {i.name: i for i in sorted(images, key=lambda i: (i.day, i.name, i.version))}.values()
    )


def fingerprint(area: Area, inputs: Inputs, day: date) -> str:
    after, dry = images_for(inputs.images, day)
    parts = [repr(area), *(f"{i.name} {i.version}" for i in after + dry)]
    for group in (inputs.height, inputs.land_cover, inputs.water_seen):
        parts += [Path(f).name for f in group]
    return _code(parts + _rules())


def _rules() -> list[str]:
    return [Path(m.__file__).read_text() for m in RULES]


def _code(parts: list[str]) -> str:
    return hashlib.sha256("\n".join(parts).encode()).hexdigest()[:16]
