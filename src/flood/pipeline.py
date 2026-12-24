"""Keeps the Flood maps of an Area up to date with the images available."""

import hashlib
import json
from dataclasses import replace
from datetime import date
from pathlib import Path

from flood import raster, reached
from flood import run as mapping
from flood.area import Area
from flood.run import DRY_SEASON, Image, Inputs, images_for

RULES = (mapping, raster, reached)  # a change to these files means every map is out of date


def refresh(area: Area, inputs: Inputs, out: Path, database: str) -> list[str]:
    """Maps the Passes that are new or whose images or rules changed. Returns their days."""
    if not (out / "land" / "land_cover.tif").exists():  # written last
        mapping.land(area, inputs, out)
    return [str(day) for day in passes(inputs) if refresh_pass(area, inputs, day, out, database)]


def refresh_pass(area: Area, inputs: Inputs, day: date, out: Path, database: str) -> bool:
    inputs = replace(inputs, images=newest(inputs.images))
    made_from = fingerprint(area, inputs, day)
    file = out / "passes" / f"{day}.json"
    if file.exists() and json.loads(file.read_text())["made_from"] == made_from:
        return False
    summary = mapping.run(area, inputs, day, out, database)
    file.parent.mkdir(parents=True, exist_ok=True)
    part = file.with_suffix(".part")  # written last and in one go, so a crash means "not done"
    part.write_text(json.dumps({**summary, "made_from": made_from}, indent=2) + "\n")
    part.rename(file)
    return True


def passes(inputs: Inputs) -> list[date]:
    return sorted({i.day for i in inputs.images if i.day.month not in DRY_SEASON})


def summaries(out: Path) -> dict[str, dict]:
    return {f.stem: json.loads(f.read_text()) for f in sorted((out / "passes").glob("*.json"))}


def newest(images: list[Image]) -> list[Image]:
    """Each image once, in its latest correction."""
    return list(
        {i.name: i for i in sorted(images, key=lambda i: (i.day, i.name, i.version))}.values()
    )


def fingerprint(area: Area, inputs: Inputs, day: date) -> str:
    after, dry = images_for(inputs, day)
    parts = [repr(area), *(f"{i.name} {i.version}" for i in after + dry)]
    for group in (inputs.height, inputs.land_cover, inputs.water_seen):
        parts += [Path(f).name for f in group]
    parts += [Path(m.__file__).read_text() for m in RULES]
    return hashlib.sha256("\n".join(parts).encode()).hexdigest()[:16]
