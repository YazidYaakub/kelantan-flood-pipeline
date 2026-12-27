# Kelantan flood data pipeline

[![CI](https://github.com/YazidYaakub/kelantan-flood-pipeline/actions/workflows/ci.yml/badge.svg?branch=main)](https://github.com/YazidYaakub/kelantan-flood-pipeline/actions/workflows/ci.yml)
[![Daily run](https://github.com/YazidYaakub/kelantan-flood-pipeline/actions/workflows/daily-check.yml/badge.svg?branch=main)](https://github.com/YazidYaakub/kelantan-flood-pipeline/actions/workflows/daily-check.yml)
[![Today's forecast](https://img.shields.io/badge/map-today's_forecast-257de0)](https://yazidyaakub.github.io/kelantan-flood-pipeline/)
[![MIT licence](https://img.shields.io/badge/licence-MIT-555555)](LICENSE)

![Apache Spark](https://img.shields.io/badge/Apache%20Spark-E25A1C?logo=apachespark&logoColor=white)
![Apache Sedona](https://img.shields.io/badge/Apache%20Sedona-D22128)
![PostGIS](https://img.shields.io/badge/PostGIS-4169E1?logo=postgresql&logoColor=white)
![DuckDB](https://img.shields.io/badge/DuckDB-383838?logo=duckdb&logoColor=white)
![Dagster](https://img.shields.io/badge/Dagster-4F43DD)
![scikit-learn](https://img.shields.io/badge/scikit--learn-F7931E?logo=scikitlearn&logoColor=white)
![XGBoost](https://img.shields.io/badge/XGBoost-1B6E8C)
![GeoParquet](https://img.shields.io/badge/GeoParquet-2E7D32)
![Cloud Optimized GeoTIFF](https://img.shields.io/badge/Cloud%20Optimized%20GeoTIFF-5C6BC0)
![Python 3.12](https://img.shields.io/badge/Python%203.12-3776AB?logo=python&logoColor=white)

Where is Kelantan, Malaysia, likely to be under water in the next three days, and which buildings and roads would the water reach? This geospatial data engineering project makes a new forecast every day and checks it against the next satellite pass.

It is built on remote sensing: radar images (SAR, synthetic aperture radar) from the Sentinel-1 satellites, which see through the cloud that covers the state for most of the monsoon.

- **Data engineering**, most of the work. The pipeline turns every full satellite pass of ten monsoons into a flood map, counts the buildings and roads the water reached, and matches each map cell with what was known 1, 2 and 3 days before: height, rivers, past floods, the last pass, the rain that fell and the rain that was forecast. It runs by itself, and a checker decides what is published.
- **Machine learning**, what the data is for. Random Forest and XGBoost are compared with simple rules, for two questions: where will water be in the next three days, and which places are [at risk](#the-flood-risk-map) when a very wet week comes? The best model makes the daily forecast. It is trained again after every new pass, and the new model is used only if it does better.

This is an experiment, not a flood warning service. For warnings, see [Public InfoBanjir](https://publicinfobanjir.water.gov.my/).

[![Each satellite pass moves through the pipeline, from radar images to flood map, counts, training dataset, model and forecast, and its flood map appears below.](docs/replay.gif)](https://yazidyaakub.github.io/kelantan-flood-pipeline/)

**[See today's forecast](https://yazidyaakub.github.io/kelantan-flood-pipeline/)**, how good the earlier ones were, and the replay above. The times and counts in it are from the real run.

## Results

As of the satellite pass on 20 December 2026. The [web page](https://yazidyaakub.github.io/kelantan-flood-pipeline/) always has the latest numbers.

- **Scale:** 221 satellite passes over the whole state at 10 metres, from November to March of ten monsoons (2017 to 2026). Radar could judge 1.9 billion map cells.
- **The largest flood**, on 29 November 2024: 21,270 hectares under water, reaching 5,334 buildings and 509 km of road.
- **Against the official map** of that day: the pipeline found 87% of the flood that Copernicus mapped, on ground both can judge. Over the 73 dates that can be compared, this ranges from 56% to 98%. On most dates the pipeline also maps water that Copernicus does not, and part of that is farm water, not flood: see [flood or farm water](#flood-or-farm-water).
- **The forecast beats both simple rules**, but it is far from exact: it found about half of the flood, and two thirds of what it marked stayed dry. [How good it is](#how-good-the-forecast-is).

- **The flood risk map** was tested once on three monsoons it had never seen: high and moderate risk covered 30% of the ground that radar can check and held 83% of the flooded area. [How it was tested, and what beats it](#the-flood-risk-map).

**[Download the dataset, flood maps and models](https://github.com/YazidYaakub/kelantan-flood-pipeline/releases/tag/live).** Every forecast is also [kept as it was made](https://github.com/YazidYaakub/kelantan-flood-pipeline/releases/tag/forecasts-2026). [Dataset v1](https://github.com/YazidYaakub/kelantan-flood-pipeline/releases/tag/dataset-v1) is the smaller, first version, which never changes.

## How it works

```mermaid
flowchart TB
  radar[Radar images<br>Sentinel-1]
  rain[Rain, fallen and forecast<br>CHIRPS, ECMWF through Open-Meteo]
  ground[Height, land cover, water<br>Copernicus GLO-30, GEDTM30,<br>ESA WorldCover, JRC]
  places[Buildings, roads, rivers, districts<br>Overture Maps]
  official[Official flood maps<br>Copernicus GFM]

  subgraph de [Data engineering]
    maps[Flood map per pass<br>rasterio, GeoTIFF]
    reached[Buildings and roads reached<br>PostGIS, recounted in DuckDB]
    cells[Match each cell with what was<br>known 1, 2 and 3 days before<br>Apache Sedona on Spark]
    dataset[(Training dataset<br>GeoParquet)]
  end

  subgraph ml [Machine learning]
    train[Train again after each pass<br>scikit-learn, XGBoost]
    keep{Better than the<br>model in use?}
    forecast[Forecast every day<br>1, 2 and 3 days ahead]
    score[Score the saved forecasts]
  end

  checker{Checker}
  live[GitHub release<br>and web page]

  radar e1@--> maps
  ground e2@--> maps
  places e3@--> reached
  ground e4@--> cells
  rain e5@--> cells
  maps e6@--> reached
  maps e7@--> cells
  cells e8@--> dataset
  dataset e9@--> train
  train e10@--> keep
  keep e11@-->|yes| forecast
  cells e12@-->|today| forecast
  maps e13@-->|next pass| score
  forecast e14@--> score
  forecast e15@--> checker
  score e16@--> checker
  reached e17@--> checker
  places e19@--> cells
  official e20@-->|compared with| maps
  checker e18@-->|passes| live

  e1@{ animation: fast }
  e2@{ animation: fast }
  e3@{ animation: fast }
  e4@{ animation: fast }
  e5@{ animation: fast }
  e6@{ animation: fast }
  e7@{ animation: fast }
  e8@{ animation: fast }
  e9@{ animation: fast }
  e10@{ animation: fast }
  e11@{ animation: fast }
  e12@{ animation: fast }
  e13@{ animation: fast }
  e14@{ animation: fast }
  e15@{ animation: fast }
  e16@{ animation: fast }
  e17@{ animation: fast }
  e18@{ animation: fast }
  e19@{ animation: fast }
  e20@{ animation: fast }

  classDef blue stroke:#257de0,stroke-width:2px
  classDef orange stroke:#d98a1f,stroke-width:2px
  class maps,cells,reached,dataset,checker,live blue
  class train,keep,forecast,score orange
  style de fill:none,stroke:#257de0
  style ml fill:none,stroke:#d98a1f
```

[Dagster](src/flood/schedule.py) runs these steps in order. The checker refuses counts on which the two engines disagree, a dataset made from an older flood map, and a forecast that used anything from its own day or later. A saved forecast that was changed stops the run when it is scored.

## Why these tools

| Tool | Why it is here |
|---|---|
| **Apache Sedona on Spark** | Only for the one heavy step. The state is 151 million cells, and each has to be matched with its ground, its rain and up to 26 passes of a monsoon. Spark splits that into tiles instead of holding it all in memory. The rows for training and for the daily forecast come out of the same code, so they cannot drift apart |
| **PostGIS** | Counts the buildings and roads near the water. Its spatial index finds the few that matter among all of them, so this needs no cluster |
| **DuckDB** | Counts them again straight from the files, with no server. If two engines disagree, the results are not published |
| **Dagster** | Knows the order of the steps, and maps only the passes that are new |
| **GeoParquet and Cloud Optimized GeoTIFF** | Open formats, so anyone can use the results in QGIS, Python or a cloud warehouse without this code |
| **scikit-learn and XGBoost** | Models for tables, which train in minutes on a free machine. That makes training again after every pass possible |
| **GitHub Actions** | One free job a day is enough, so no server sits idle |

To cover a whole country, the first things to change would be where Spark runs (a cluster, not one machine) and where the results live (cloud storage, not a GitHub release).

## How flooding is found

A cell of 10 by 10 metres is mapped as flooded when open water would explain what the radar sees: the signal is low in both radar types, and clearly lower than in the dry months of the same year seen from the same direction. Permanent water is left out.

| Problem in the source data | What the pipeline does |
|---|---|
| The satellite passes in two directions, and the same ground looks different from each | Compares images only within one direction |
| Trees and buildings hide the water under them | Calls that ground unknown, never dry |
| Newly planted rice fields look like water in one radar type | Asks for both types to agree |
| Steep slopes cast radar shadows | Calls them unknown |
| An image arrives twice, or is corrected later | Uses the newest, and remakes only the maps that depend on it |
| A pass covers only part of the state | Leaves it out of the counts and lists it |
| Rainfall is published weeks late, and its server is sometimes busy | Keeps the days it has, fills the missing ones from a second source, and marks those rows |
| Anything from the day itself would give the answer away | Uses only what was known on the day the forecast is made |
| Under trees and roofs radar can see some floods, but can never tell that it is dry | Leaves that ground out of training and forecasts, or a model would learn that it is always flooded |

## Flood or farm water?

Radar finds water. It cannot see why the water is there, and a rice field that a farmer filled looks the same as one under a flood. This is the main weakness of the maps, and it was tested instead of assumed:

- **Is it water at all?** Mostly yes. On 12 dates with a clear Sentinel-2 photo within a day, 95% of what only this pipeline had mapped looked like water in the photo. That test is a loose one, and there are no clear photos of the largest floods.
- **Is it flood?** Often not in the later months. Of the water mapped here, Copernicus also calls 53% flood in November, but only 8% in January and 6% in February.
- **What did not work:** a rule that calls water normal if the same field was also wet at that time of year in other monsoons. The pass marks were written down first: keep 80% of the large floods that Copernicus also maps, and remove half of the mapped water in dry weather in January and February. It removed 65%, but kept just under 80%, and on some dates it hid half of the flood or more. The low fields that farmers fill are the same ones that flood, at the same time of year. So the rule is not used.
- **What is done instead:** the web page shows how much rain fell in the week before each pass, and says so when it was dry.

River levels or irrigation dates would probably settle it. No open source for them was found.

## How good the forecast is

The question for the model: **given what is known today, how likely is this place to be under water 1, 2 or 3 days from now?** For each 10-metre cell it gets the height, slope, land cover, distance to and height above the nearest river, how often it flooded in earlier monsoons, what the last satellite pass saw there and nearby, the rain of the last 3 and 30 days, and the rain that is forecast.

Each model was trained on some monsoons and tested on a later one, for every monsoon from 2020 to 2025. The best was chosen on those. The 2026 monsoon played no part in the choice:

| | Ranking score, 2020 to 2025 | Flood found | False alarms | Ranking score, 2026 |
|---|---|---|---|---|
| Rule: "same as the last pass" | 0.12 | 33% | 68% | 0.10 |
| Rule: "where it flooded before" | 0.16 | 38% | 83% | 0.10 |
| Logistic regression | 0.30 | 49% | 70% | 0.27 |
| Random Forest (coarse) | 0.35 | 49% | 67% | 0.28 |
| XGBoost (deep) | 0.36 | 51% | 67% | 0.28 |
| XGBoost (shallow) | 0.36 | 49% | 66% | 0.26 |
| **Random Forest (fine), chosen** | **0.36** | **49%** | **66%** | **0.29** |

- **Ranking score** (average precision): how well the places that flooded are at the top of the list. Pure luck gets 0.02 (0.01 in 2026) and 1 is perfect.
- **Flood found** and **false alarms** go together: a lower limit finds more of the flood and marks more ground that stays dry.

- **What it shows:** the data holds real information about where water will be. The models rank flooded places about twice as well as the better rule.
- **What it does not show:** that this can be trusted as a warning. On the earlier monsoons the chosen model found about half of the flood, and two thirds of what it marked stayed dry. On 2026 it found 26%, and 61% of what it marked stayed dry.
- **The models are close to each other.** Random Forest won by 0.001 over XGBoost (shallow), and in an earlier full run XGBoost won by as little. Either would do. The table shows the run that is live now.

**Does the rain forecast flatter the scores?** Before February 2024 nobody kept what was forecast days ahead, so for those passes a forecast made closer to the day stands in. On the passes with the real forecasts, the chosen model scored 0.36 and found 43% of the flood. On the others it scored 0.37 and found 52%.

**Do the stated chances hold?** Roughly. In the middle they are a little too high, and at the top too low. Of the places given a chance of about 24%, 21% flooded. Of those given about 55%, 50% did, and of those given about 86%, 96%.

**2026 was scored twice.** The first time, the forecast counted far too many buildings. The cause was the ground under trees and roofs, which was in the training data only when it was flooded. It is now left out, and every model was trained and scored again. The figures here are from the second time.

## The flood risk map

The forecast is about days. This map is about places: **where is water likely to stand when a very wet week comes**, with at least 150 mm of rain over the state? It learns only from the 22 satellite passes that followed such weeks, because after drier ones much more of the mapped water is farm water.

The model gets the shape of the land (height, slope, curvature, wetness index, height above the river and above the land around), the distance to rivers, the land cover and that week's rain. It is not told where it flooded before.

The model was chosen by leaving out one whole monsoon at a time. Then the finished map was tested **once** on 2019, 2022 and 2025, which had been kept sealed:

| | Needed | Got |
|---|---|---|
| Flooded area on high and moderate risk ground, which is 30% of what radar can check | 70% | **83%** |
| Ranking score, against the rule "lower land floods first" | above 0.13 | **0.21** |

What you should know before you trust it:

- **A simple rule does better where there is a record.** "Where it flooded before" scored 0.30 in the same test. Beating it was the first pass mark. The model lost to it while it was being chosen (0.23 against 0.33), and the mark was changed then, before the sealed monsoons were opened. The model was kept because that rule knows nothing about the 94% of the state where radar cannot see past floods.
- **On that hidden ground it only estimates**, and nothing can check it. Close to fields that often flood it called such ground low risk far too often. So there the map shows only high and moderate, and calls the rest not known, never low.
- **99% of the high risk ground that radar can check is cropland**, mostly rice. It does flood, but some of the water it learned from was farm water. Counting only water that Copernicus also calls flood, the map scores 0.14 and the rule "lower land floods first" 0.12.
- **Three sealed monsoons are few**, ten passes in all, and they had been used before to choose the model of the daily forecast.
- **The height data mattered.** The first version used heights that include trees and roofs, and nearly every town came out safe. The map now uses heights of the bare ground.

It is remade once a year, after the monsoon ends, by [its own job](.github/workflows/flood-risk.yml). That job first tests the old map on the monsoon it has not seen. If a map fails, it is not shown, and its scores still are.

## When the model is trained again

A forecast needs new rain every day, but a model can only learn when it sees where it really flooded. So the two run at different speeds:

| When | What happens |
|---|---|
| **Every day** | New rain comes in, and the model in use makes a forecast for the next three days. It is saved and never changed |
| **After each new satellite pass**, about every 6 days | 1. The forecasts that were saved for that day are scored<br>2. The model in use and the waiting model are compared on the new pass, which neither has seen<br>3. The waiting model takes over only if it was better on average over five passes with at least 100 hectares of flood<br>4. A new waiting model is trained on everything, the new pass included |

More data does not always make a model better, which is why a new one has to prove it first. Every score and decision is on the web page, bad ones too. A pass that arrives late, after a newer one, is scored and learned from but decides nothing.

**How the future is kept out:** a row for a pass holds only what was known when a forecast for that day would have been made. The flood history counts earlier monsoons only, and the rain ahead is what was forecast at the time, not what fell. For older passes that is the forecast from the evening before, a little older than the one the daily run gets. Before February 2024 the exact forecast was not archived, so the closest one that was kept stands in, and those rows are marked. That one was made closer to the day, so it is better than what was really known.

## How it is deployed

Everything runs on GitHub, so there is no server to look after or pay for.

1. **A schedule starts it.** Every day at 09:17 UTC, or somewhat later when GitHub is busy, a [GitHub Actions job](.github/workflows/daily-check.yml) starts a fresh Linux machine, installs the pipeline and loads what the last run saved.
2. **A new pass is processed**, if there is one. Dagster maps only the new images, Spark matches the cells, and the models are scored, compared and trained as above.
3. **The forecast is made** from the latest rain, on days without a pass too.
4. **The checker decides.** If it finds a problem, nothing is published and the page keeps its last good results.
5. **The results are stored** as files in [GitHub releases](https://github.com/YazidYaakub/kelantan-flood-pipeline/releases). The next run starts from them, because the machine is deleted after every run.
6. **The web page is rebuilt** by [another job](.github/workflows/pages.yml), which checks the results once more and puts them on GitHub Pages.

The ten monsoons were mapped once, on 20 machines at the same time: see the [Full run](.github/workflows/full-run.yml). It is needed only when the rules change.

Code changes go through a pull request, and cannot be merged until the [tests](.github/workflows/ci.yml) pass. The 2026 monsoon is followed to the end of March 2027.

## How it is checked

- **Tests** run the whole pipeline on small made-up floods where every answer is known.
- **A second engine:** PostGIS counts the buildings and roads, and DuckDB counts them again from the files.
- **An official map:** each flood map is compared with the one from the Copernicus [Global Flood Monitoring](https://global-flood.emergency.copernicus.eu/) service. Both start from the same satellite images, so this is a cross-check, not proof.
- **Saved forecasts:** each one gets a fingerprint when it is made, and is scored only if it still matches.
- **A checker** refuses to publish results when any of this does not add up.

## Limits

- Radar cannot see through trees and roofs, and Kelantan is mostly forest: only about 6% of the state can be judged, most of it on the northern plain. Real flooding was larger than what is mapped here, and the forecast says nothing about that hidden ground.
- The satellite passes every 6 days or so. Floods that came and went in between are missed, and most forecasts can never be checked.
- Water that farmers keep in their rice fields is mapped as flood too, most of all in January and February, and the model learns from it: see [flood or farm water](#flood-or-farm-water).
- The count of buildings likely to be reached is often too low, because the forecast leaves out the ground between houses. For 20 December 2026 the model would have said 94, and the flood map shows 609.
- "Reached" means water within 20 metres. It is an estimate, and does not mean damaged. For older monsoons, the buildings and roads are those of today.
- The large flood of December 2014 is not included: there were too few radar images then.

## Try it

You need [uv](https://docs.astral.sh/uv/), Docker, and Java 17 or 21. No accounts.

```sh
make db test   # the whole pipeline on a made-up flood, about a minute
```

With real data: flood maps for the area around Kota Bharu. This downloads a few gigabytes:

```sh
uv run python -m flood places                     # buildings, roads, rivers, districts
uv run python -m flood map kota-bharu 2024 north  # flood maps, one direction at a time
make dagster                                      # or see and run every step from a browser
```

## Data

| Source | Used for | Licence |
|---|---|---|
| [Sentinel-1 RTC](https://planetarycomputer.microsoft.com/dataset/sentinel-1-rtc) | Radar images | CC BY 4.0. Contains modified Copernicus Sentinel data |
| [Copernicus GLO-30](https://planetarycomputer.microsoft.com/dataset/cop-dem-glo-30) | Height | Free with credit: © DLR e.V. 2010-2014 and © Airbus Defence and Space GmbH 2014-2018, provided under Copernicus by the European Union and ESA |
| [GEDTM30](https://doi.org/10.5281/zenodo.14900181) | Height of the bare ground, for the flood risk map | CC BY 4.0. Ho and Hengl, OpenLandMap |
| [ESA WorldCover 2021](https://esa-worldcover.org/) | Land cover | CC BY 4.0 |
| [JRC Global Surface Water](https://global-surface-water.appspot.com/) | Permanent water | Free with credit: EC JRC/Google |
| [CHIRPS v3](https://www.chc.ucsb.edu/data/chirps3) | Rain that fell | CC BY 4.0. Climate Hazards Center, UC Santa Barbara |
| [ECMWF](https://www.ecmwf.int/en/forecasts/datasets/open-data) through [Open-Meteo](https://open-meteo.com/) | Rain that is forecast, and a backup for rain that fell | CC BY 4.0, free for non-commercial use |
| [Overture Maps](https://docs.overturemaps.org/attribution/) | Buildings, roads, rivers, districts | ODbL. © OpenStreetMap contributors, Overture Maps Foundation and others |
| [Copernicus GFM](https://global-flood.emergency.copernicus.eu/) | Comparison only | Open with credit to the Copernicus Emergency Management Service |

The code is under the [MIT licence](LICENSE). Terms are defined in the [glossary](GLOSSARY.md).
