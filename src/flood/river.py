"""Daily flow of the Sungai Kelantan, for the web page.

The flow is simulated by the Copernicus flood service (GloFAS), not measured. It does not go
into the Training dataset: between 2024 and 2025 it did not make the simple model any better.
"""

import json
from datetime import UTC, datetime, timedelta

from flood.rain import _open
from flood.season import span

SOURCE = "https://flood-api.open-meteo.com/v1/flood"
NEAR_TANAH_MERAH = (5.775, 102.125)  # the middle of a 5 km square that holds the main river


def flow(monsoons: list[int]) -> dict[str, float]:
    """Cubic metres a second for every day of these Monsoons, up to yesterday."""
    yesterday = datetime.now(UTC).date() - timedelta(1)
    found = {}
    for monsoon in monsoons:
        first, last = span(monsoon)
        where = "latitude={}&longitude={}".format(*NEAR_TANAH_MERAH)
        when = f"start_date={first}&end_date={min(last, yesterday)}"
        answer = json.loads(_open(f"{SOURCE}?{where}&daily=river_discharge&{when}"))["daily"]
        found |= {
            day: round(value)
            for day, value in zip(answer["time"], answer["river_discharge"], strict=True)
            if value is not None
        }
    return found
