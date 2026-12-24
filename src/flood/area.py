"""The piece of land being mapped, as a grid of 10 metre Cells."""

from collections.abc import Iterator
from dataclasses import dataclass, replace

from affine import Affine

CELL = 10  # metres


@dataclass(frozen=True)
class Area:
    name: str
    crs: str
    left: int
    top: int
    width: int  # in Cells
    height: int
    block: int = 2_048  # Cells worked on at once, so that the whole state fits in memory

    @property
    def transform(self) -> Affine:
        return Affine(CELL, 0, self.left, 0, -CELL, self.top)

    def part(self, row: int, col: int, height: int, width: int) -> "Area":
        left, top = self.left + col * CELL, self.top - row * CELL
        return replace(self, left=left, top=top, width=width, height=height)

    def blocks(self, margin: int) -> Iterator[tuple["Area", tuple, tuple, tuple]]:
        """Each block with its surroundings: as an Area, where the block goes, how to trim the
        surroundings off, and where the block with its surroundings lies."""
        for row in range(0, self.height, self.block):
            for col in range(0, self.width, self.block):
                bottom, right = (
                    min(row + self.block, self.height),
                    min(col + self.block, self.width),
                )
                r0, c0 = max(row - margin, 0), max(col - margin, 0)
                r1, c1 = min(bottom + margin, self.height), min(right + margin, self.width)
                yield (
                    self.part(r0, c0, r1 - r0, c1 - c0),
                    (slice(row, bottom), slice(col, right)),
                    (slice(row - r0, bottom - r0), slice(col - c0, right - c0)),
                    (slice(r0, r1), slice(c0, c1)),
                )


KOTA_BHARU = Area("kota-bharu", "EPSG:32648", left=165_000, top=695_000, width=4_000, height=4_500)
KELANTAN = Area("kelantan", "EPSG:32648", left=93_000, top=691_500, width=14_820, height=18_820)
AREAS = {a.name: a for a in (KOTA_BHARU, KELANTAN)}
