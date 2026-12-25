"""The facts a Forecast is made from."""

LAND = {
    "height": "float",
    "slope": "float",
    "river_metres": "float",
    "above_river": "float",
    "above_surroundings": "float",
    "land_cover": "int",
}
# What a model may use. All of it was known on the issue day.
KNOWN = (
    *LAND,
    "history",
    "last_flooded",
    "last_nearby",
    "last_signal",
    "last_days_ago",
    "rain_3_days",
    "rain_30_days",
    "state_rain_3_days",
    "rain_ahead",
    "state_rain_ahead",
)
