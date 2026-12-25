# Kelantan flood pipeline

[![CI](https://github.com/YazidYaakub/kelantan-flood-pipeline/actions/workflows/ci.yml/badge.svg?branch=main)](https://github.com/YazidYaakub/kelantan-flood-pipeline/actions/workflows/ci.yml)
[![See the floods](https://img.shields.io/badge/map-see_the_floods-257de0)](https://yazidyaakub.github.io/kelantan-flood-pipeline/)
[![MIT licence](https://img.shields.io/badge/licence-MIT-555555)](LICENSE)

![Apache Spark](https://img.shields.io/badge/Apache%20Spark-E25A1C?logo=apachespark&logoColor=white)
![Apache Sedona](https://img.shields.io/badge/Apache%20Sedona-D22128)
![PostGIS](https://img.shields.io/badge/PostGIS-4169E1?logo=postgresql&logoColor=white)
![DuckDB](https://img.shields.io/badge/DuckDB-383838?logo=duckdb&logoColor=white)
![Dagster](https://img.shields.io/badge/Dagster-4F43DD)
![GeoParquet](https://img.shields.io/badge/GeoParquet-2E7D32)
![Cloud Optimized GeoTIFF](https://img.shields.io/badge/Cloud%20Optimized%20GeoTIFF-5C6BC0)
![Python 3.12](https://img.shields.io/badge/Python%203.12-3776AB?logo=python&logoColor=white)

When Kelantan, Malaysia, floods, which buildings and roads does the water reach? This pipeline answers that from satellite radar, which sees through the cloud that covers the state for most of the monsoon. It has mapped three monsoons and is still following the third: a daily check maps every new satellite pass.

The project has two parts:

- **Data engineering**, most of the work. It uses eight public sources, turns each full satellite pass into a flood map, counts the buildings and roads the water reached, and matches every map cell of every pass with height, land cover, rivers and rain: over 200 million rows. It runs by itself, and a checker decides what is published.
- **Machine learning**, what the data is for. The pipeline publishes a labelled training dataset. One simple model learns from the 2024 and 2025 monsoons and is tested on 2026, to show that the dataset is useful. It does not forecast floods.

This is a demo project, not a flood warning service. For warnings, see [Public InfoBanjir](https://publicinfobanjir.water.gov.my/).

[![Each satellite pass moves through the pipeline, from radar images to flood map, counts, training dataset and checker, and its flood map appears below. On 29 November 2024 water covers 21,270 hectares and reaches 5,334 buildings.](docs/replay.gif)](https://yazidyaakub.github.io/kelantan-flood-pipeline/)

**[Open the map](https://yazidyaakub.github.io/kelantan-flood-pipeline/)** to pause it, pick a date, or see the whole state. The animation above is a recording of it. The times and counts are from the real run.

## Results

As of the satellite pass on 20 December 2026. The [web page](https://yazidyaakub.github.io/kelantan-flood-pipeline/) always has the latest numbers.

- **The largest flood**, on 29 November 2024: 21,270 hectares under water, reaching 5,334 buildings and 509 km of road.
- **Against the official map** of that day: the pipeline found 87% of the flood that Copernicus mapped, on ground both can judge. Over the 16 dates that can be compared, this ranges from 66% to 94%. On most dates the pipeline also maps water that Copernicus does not.
- **Scale:** 26 satellite passes over the whole state at 10 metres, matched with height, land cover, rivers and rain into 229 million rows.
- **A dataset for machine learning:** 3.2 million labelled cells, balanced between flooded and dry. To show it is usable, a simple model trained on 2024 and 2025 was tested on 2026: 75% correct (AUC 0.81), against 53% (AUC 0.63) for the rule "low ground floods". The web page shows its guess for one 2026 date beside what radar saw. It is a test of the dataset, not a forecast.

**[Download the full dataset and flood maps](https://github.com/YazidYaakub/kelantan-flood-pipeline/releases/tag/live).** [Dataset v1](https://github.com/YazidYaakub/kelantan-flood-pipeline/releases/tag/dataset-v1) is a fixed copy that never changes.

## How it works

```mermaid
flowchart TB
  radar[Radar images<br>Sentinel-1]
  ground[Ground<br>height, land cover, water,<br>buildings, roads, rivers]
  rain[Daily rainfall<br>with a backup source]

  subgraph de [Data engineering]
    maps[Flood map per pass<br>rasterio, GeoTIFF]
    cells[Match every cell<br>Apache Sedona on Spark]
    reached[Buildings and roads reached<br>PostGIS, recounted in DuckDB]
    dataset[(Training dataset<br>GeoParquet)]
  end

  subgraph ml [Machine learning]
    train[Train a simple model<br>scikit-learn]
    test[Test it on 2026<br>scikit-learn]
  end

  checker{Checker}
  live[GitHub release<br>and web page]

  radar e1@--> maps
  ground e2@--> maps
  ground e3@--> reached
  ground e4@--> cells
  rain e5@--> cells
  maps e6@--> reached
  maps e7@--> cells
  cells e8@--> dataset
  reached e9@--> checker
  dataset e10@--> checker
  dataset e11@-->|2024, 2025| train
  dataset e12@-->|2026| test
  train e13@--> test
  test e14@--> checker
  checker e15@-->|passes| live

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

  classDef blue stroke:#257de0,stroke-width:2px
  classDef orange stroke:#d98a1f,stroke-width:2px
  class maps,cells,reached,dataset,checker,live blue
  class train,test orange
  style de fill:none,stroke:#257de0
  style ml fill:none,stroke:#d98a1f
```

The checker and publishing are data engineering too. Dagster runs the steps up to publishing, started by a daily check on GitHub Actions. The checker also refuses a model that is older than the dataset or no better than guessing.

## Why these tools

| Tool | Why it is here |
|---|---|
| **Apache Sedona on Spark** | Only for the one heavy step. The state is 151 million cells, and each has to be matched across 26 passes: almost 4 billion combinations before the hidden ground is dropped. Spark splits that into tiles instead of holding it all in memory |
| **PostGIS** | Counts the buildings and roads near the water. Its spatial index finds the few that matter among all of them, so this needs no cluster |
| **DuckDB** | Counts them again straight from the files, with no server. If two engines disagree, the results are not published |
| **Dagster** | Knows the order of the steps and stops before publishing if the checker finds a problem |
| **GeoParquet and Cloud Optimized GeoTIFF** | Open formats, so anyone can use the results in QGIS, Python or a cloud warehouse without this code |
| **GitHub Actions** | A new pass comes only every few days, so a free daily job is enough and no server sits idle |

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
| Rain on the day of the pass would give the answer away | Counts only rain from before that day |

## How it stays up to date

Once a day, a [GitHub Actions job](.github/workflows/daily-check.yml) asks whether the satellite has passed since the last run. If it has, Dagster fetches only the new images, maps them and rebuilds the dataset and the page. If the checker finds a problem, nothing is published and the page keeps its last good results. The satellite covers all of Kelantan about every 6 days, so this is not live monitoring. The 2026 monsoon is followed to the end of March 2027; 2024 and 2025 cover November and December.

There is no server to pay for: the results live in a [GitHub release](https://github.com/YazidYaakub/kelantan-flood-pipeline/releases/tag/live).

## How it is checked

- **Tests** run the whole pipeline on a small made-up flood where every answer is known.
- **A second engine:** PostGIS counts the buildings and roads, and DuckDB counts them again from the files.
- **An official map:** each flood map is compared with the one from the Copernicus [Global Flood Monitoring](https://global-flood.emergency.copernicus.eu/) service. Both start from the same satellite images, so this is a cross-check, not proof.
- **A checker** refuses to publish results when any of this does not add up.

## Limits

- Radar cannot see through trees and roofs, and Kelantan is mostly forest: only about 6% of the state can be judged, most of it on the northern plain. Real flooding was larger than what is mapped here.
- "Reached" means flood water was mapped within 20 metres. It is an estimate, and does not mean damaged.
- Some wet rice fields are still mapped as flood, mostly before the main floods.
- The satellite passes every 6 days or so. Floods that came and went in between are missed.

## Try it

You need [uv](https://docs.astral.sh/uv/), Docker, and Java 17 or 21. No accounts.

```sh
make db test   # the whole pipeline on a made-up flood, about a minute
```

With real data, for the area around Kota Bharu. This downloads a few gigabytes:

```sh
uv run python -m flood places                     # buildings, roads, rivers, districts
uv run python -m flood map kota-bharu 2024 north  # flood maps, one direction at a time
uv run python -m flood map kota-bharu 2024 south
uv run python -m flood land kota-bharu            # height, slope, distance to rivers
uv run python -m flood cells kota-bharu
uv run python -m flood finish kota-bharu
uv run python -m flood page kota-bharu            # then open site/ with any web server
make dagster                                      # or run the same steps from a browser
```

The whole state runs on GitHub's free machines, in about two hours: see the [Full run](.github/workflows/full-run.yml) workflow. It is needed only when the rules change.

## Data

| Source | Used for | Licence |
|---|---|---|
| [Sentinel-1 RTC](https://planetarycomputer.microsoft.com/dataset/sentinel-1-rtc) | Radar images | CC BY 4.0. Contains modified Copernicus Sentinel data |
| [Copernicus GLO-30](https://planetarycomputer.microsoft.com/dataset/cop-dem-glo-30) | Height | Free with credit: © DLR e.V. 2010-2014 and © Airbus Defence and Space GmbH 2014-2018, provided under Copernicus by the European Union and ESA |
| [ESA WorldCover 2021](https://esa-worldcover.org/) | Land cover | CC BY 4.0 |
| [JRC Global Surface Water](https://global-surface-water.appspot.com/) | Permanent water | Free with credit: EC JRC/Google |
| [CHIRPS v3](https://www.chc.ucsb.edu/data/chirps3) | Rainfall | CC BY 4.0. Climate Hazards Center, UC Santa Barbara |
| [Open-Meteo](https://open-meteo.com/) | Backup rainfall, and river flow simulated by Copernicus GloFAS | CC BY 4.0, free for non-commercial use |
| [Overture Maps](https://docs.overturemaps.org/attribution/) | Buildings, roads, rivers, districts | ODbL. © OpenStreetMap contributors, Overture Maps Foundation and others |
| [Copernicus GFM](https://global-flood.emergency.copernicus.eu/) | Comparison only | Open with credit to the Copernicus Emergency Management Service |

The code is under the [MIT licence](LICENSE). Terms are defined in the [glossary](GLOSSARY.md).
