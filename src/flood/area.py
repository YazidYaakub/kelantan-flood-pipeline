"""The piece of land being mapped, as a grid of 10 metre Cells."""

from dataclasses import dataclass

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

    @property
    def transform(self) -> Affine:
        return Affine(CELL, 0, self.left, 0, -CELL, self.top)


KOTA_BHARU = Area("kota-bharu", "EPSG:32648", left=165_000, top=695_000, width=4_000, height=4_500)
