# Kelantan flood pipeline

Which roads and buildings did the water reach? This pipeline turns public radar images of Kelantan, Malaysia, into flood maps for the monsoons of 2024, 2025 and 2026, counts what the water reached in each district, and prepares a dataset for machine learning.

Radar is used because it sees through cloud, which covers Kelantan for most of the monsoon. This is a demo project, not a flood warning service. For warnings, see [Public InfoBanjir](https://publicinfobanjir.water.gov.my/).

```mermaid
flowchart TB
  radar[Sentinel-1 radar images]
  land[Height, land cover,<br>permanent water]
  overture[Buildings, roads,<br>rivers, districts]
  rain[Daily rainfall]

  subgraph dagster [Dagster runs each monsoon]
    maps[Flood map per pass<br>rasterio, Cloud Optimized GeoTIFF]
    reached[Buildings and roads reached<br>PostGIS, recounted in DuckDB]
    cells[Each 10 m cell with its place and rain<br>Apache Sedona on Spark]
    dataset[Training dataset<br>GeoParquet]
    checker{Checker}
  end

  radar --> maps
  land --> maps
  maps --> reached
  overture --> reached
  maps --> cells
  overture --> cells
  rain --> cells
  cells --> dataset
  reached --> checker
  dataset --> checker
```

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
| Rain on the day of the pass would give the answer away | Counts only rain from before that day |

## How it is checked

- **Tests** run the whole pipeline on a small made-up flood where every answer is known.
- **A second engine:** PostGIS counts the buildings and roads, and DuckDB counts them again from the files.
- **An official map:** each flood map is compared with the one from the Copernicus [Global Flood Monitoring](https://global-flood.emergency.copernicus.eu/) service. Both start from the same satellite images, so this is a cross-check, not proof.
- **A checker** refuses to publish results when any of this does not add up.

## Limits

- Radar cannot see through trees and roofs, which cover most of Kelantan. Real flooding was larger than what is mapped here.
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
make dagster                                      # or run the same steps from a browser
```

The whole state runs on GitHub's free machines: see the [Full run](.github/workflows/full-run.yml) workflow.

## Data

| Source | Used for | Licence |
|---|---|---|
| [Sentinel-1 RTC](https://planetarycomputer.microsoft.com/dataset/sentinel-1-rtc) | Radar images | CC BY 4.0. Contains modified Copernicus Sentinel data |
| [Copernicus GLO-30](https://planetarycomputer.microsoft.com/dataset/cop-dem-glo-30) | Height | Free with credit: © DLR e.V. 2010-2014 and © Airbus Defence and Space GmbH 2014-2018, provided under Copernicus by the European Union and ESA |
| [ESA WorldCover 2021](https://esa-worldcover.org/) | Land cover | CC BY 4.0 |
| [JRC Global Surface Water](https://global-surface-water.appspot.com/) | Permanent water | Free with credit: EC JRC/Google |
| [CHIRPS v3](https://www.chc.ucsb.edu/data/chirps3) | Rainfall | CC BY 4.0. Climate Hazards Center, UC Santa Barbara |
| [Overture Maps](https://docs.overturemaps.org/attribution/) | Buildings, roads, rivers, districts | ODbL. © OpenStreetMap contributors, Overture Maps Foundation and others |
| [Copernicus GFM](https://global-flood.emergency.copernicus.eu/) | Comparison only | Open with credit to the Copernicus Emergency Management Service |

The code is under the [MIT licence](LICENSE). Terms are defined in the [glossary](GLOSSARY.md).
