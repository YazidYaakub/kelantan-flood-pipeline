The results shown on the [web page](https://yazidyaakub.github.io/kelantan-flood-pipeline/): a daily flood forecast for Kelantan, Malaysia, and the data behind it. The files are replaced when there is something new. The forecasts themselves are in [their own release](https://github.com/YazidYaakub/kelantan-flood-pipeline/releases/tag/forecasts-2026), where none is ever replaced.

**For your own work**

- `training_dataset.parquet`: a sample of 10-metre cells from every full satellite pass of the monsoons from 2017 (November to March), as GeoParquet. Each cell has three rows, with what was known 1, 2 and 3 days before the pass. The columns are explained below.
- `training_dataset.json`: its version, the number of rows of each monsoon, and which flood maps it was made from.
- `monsoon-2017.tar.gz` and so on: for each pass of that monsoon, the flood map as a Cloud Optimized GeoTIFF (0 dry, 1 flooded, 2 permanent water, 255 unknown), and the flood outlines, buildings and roads within 20 metres of the water as GeoParquet.
- `flood-risk-map.tif`: which places are likely to be under water when a very wet week comes, as a Cloud Optimized GeoTIFF: 1 low, 2 moderate, 3 high, and where trees or buildings hide the ground, 12 and 13 for an estimate of moderate and high, and 10 for not known, which does not mean safe. Experimental, and not official.
- `flood-risk-by-district.csv`: buildings and road within 20 metres of high, or of high or moderate, risk. `checked` counts only ground that radar can check.
- `flood-risk-training-rows.parquet`: what that map learned from.
- `results.json`: all the counts and scores.

`state.tar.gz` (which holds the models), `history.tar`, `samples.tar`, the `land-` files (height, slope, rivers and land cover), `largest.tar.gz`, `rain.tar.gz`, `risk.tar.gz` and `page-data.tar.gz` are what the next daily run starts from. `risk-next-year.tar` is for testing the flood risk map on the next monsoon.

**Columns of the training dataset**

| Column | What it is |
|---|---|
| `flooded` | what the flood map says on `day`: the answer |
| `stands_for` | how many cells this row stands for. About as many dry cells as flooded ones are kept of each pass, up to 5,000 of each. Use this as the weight, or flooding looks far more common than it is |
| `day`, `lead`, `issue_day`, `monsoon` | the pass, how many days ahead, the day on which this was known, and the year the monsoon began |
| `height`, `slope`, `land_cover` | metres, degrees, [ESA WorldCover code](https://esa-worldcover.org/) |
| `river_metres`, `above_river`, `above_surroundings` | distance to the nearest river (at most 5,000), height above it, and height above the land around |
| `history` | percent of the passes in earlier monsoons that found it flooded. Empty in 2017, the first one |
| `last_flooded`, `last_nearby`, `last_signal`, `last_days_ago` | the last pass before the issue day, in the same monsoon: was it flooded, percent flooded within about half a kilometre, change of the radar signal in dB, and how long ago |
| `rain_3_days`, `rain_30_days`, `state_rain_3_days` | millimetres that fell before the issue day, here and on average over the state. `backup_rain` marks rows with days from the coarser backup source |
| `rain_ahead`, `state_rain_ahead` | millimetres forecast from the issue day up to and including `day` |
| `ahead_kind` | `saved` or `live`: what was forecast on the issue day. `stand-in`: before February 2024 that was not archived, so a forecast made closer to the day is used. It is better than what was really known |

**Read this before training on it.** Test on a later monsoon than you train on, never on a random split: cells of one pass look alike. The answers are flood maps made from radar, not observations on the ground. Radar cannot tell flooded from dry under trees and roofs, so that ground is not in the dataset at all. Water that farmers keep in rice fields is labelled as flooded too, most of all in January and February.

**Licences.** The flood maps are under [CC BY 4.0](https://creativecommons.org/licenses/by/4.0/). Everything else uses OpenStreetMap data, so it is under the [ODbL](https://opendatacommons.org/licenses/odbl/): share it with credit, and share what you build from it under the same licence.

**Credits.** Contains modified Copernicus Sentinel data 2017 to 2026. © OpenStreetMap contributors, Overture Maps Foundation and others. © ESA WorldCover project 2021. Bare ground heights: GEDTM30, Ho and Hengl, OpenLandMap, CC BY 4.0. CHIRPS v3: Climate Hazards Center, UC Santa Barbara. Forecast rain and backup rain: ECMWF through [Open-Meteo.com](https://open-meteo.com/), CC BY 4.0. EC JRC/Google. Copernicus GLO-30: © DLR e.V. 2010-2014 and © Airbus Defence and Space GmbH 2014-2018, provided under Copernicus by the European Union and ESA.
