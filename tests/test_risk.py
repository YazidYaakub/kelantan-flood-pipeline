"""The flood risk map of a made-up valley."""

import numpy as np
import pytest
import rasterio
import valley


def layer(out, name):
    with rasterio.open(out / f"{name}.tif") as f:
        return f.read(1)


@pytest.fixture(scope="module")
def made(tmp_path_factory):
    return valley.make(tmp_path_factory.mktemp("valley"))


def test_water_gathers_at_the_bottom_of_the_valley_and_not_on_its_sides(made):
    _, _, out = made
    wet = layer(out, "risk/wetness")
    bottom, side = wet[60:110, 58:63], wet[60:110, 85:95]
    assert np.median(bottom) > np.median(side) + 3
    # More land drains through the river further south.
    assert np.median(wet[90:110, 58:63]) > np.median(wet[5:25, 58:63])


def test_the_bottom_of_the_valley_is_hollow_and_its_sides_are_straight(made):
    _, _, out = made
    bend = layer(out, "risk/curvature")
    assert bend[60, 59:62].min() < -0.1
    assert abs(bend[40:80, 80:95]).max() < 0.05
