The results shown on the [web page](https://yazidyaakub.github.io/kelantan-flood-pipeline/).

- `training_dataset.parquet`: one row per 10-metre cell and satellite pass, as GeoParquet, with an equal number of flooded and dry cells. `split` says `train` (2024 and 2025) or `test` (2026). Facts: height (m), slope (degrees), distance to a river (m, at most 5,000), land cover ([ESA WorldCover codes](https://esa-worldcover.org/)), and rain in the 3 and 30 days before the pass (mm). The main rain source publishes late. Until it does, a coarser one fills the missing days, and `backup_rain` is true for those rows.
- `training_dataset.json`: its version, and which flood maps it was made from.
- `flood-maps.tar.gz`: a Cloud Optimized GeoTIFF per pass. 0 dry, 1 flooded, 2 permanent water, 255 unknown.
- `reached.tar.gz`: flood outlines, and the buildings and roads within 20 metres of them, as GeoParquet.
- `overture-kelantan.tar`: the buildings, roads, rivers and districts used. Overture removes old releases, so they are kept here.
- `results.json`: all the counts.

In the `live` release, these files are replaced whenever a new satellite pass is mapped. Numbered releases never change. `passes.tar.gz`, `rain.tar.gz` and `page-data.tar.gz` are for the pipeline itself.

**Read this before training on it.** The labels are flood maps made from radar, not observations on the ground. Radar cannot see under trees and buildings, so those cells are not in the dataset at all, and some wet rice fields are labelled as flooded.

**Licences.** The flood maps are under [CC BY 4.0](https://creativecommons.org/licenses/by/4.0/). Everything else uses OpenStreetMap data, so it is under the [ODbL](https://opendatacommons.org/licenses/odbl/): share it with credit, and share what you build from it under the same licence.

**Credits.** Contains modified Copernicus Sentinel data 2024 to 2026. © OpenStreetMap contributors, Overture Maps Foundation and others. © ESA WorldCover project 2021. CHIRPS v3: Climate Hazards Center, UC Santa Barbara. Backup rain: [Open-Meteo.com](https://open-meteo.com/), CC BY 4.0. EC JRC/Google. Copernicus GLO-30: © DLR e.V. 2010-2014 and © Airbus Defence and Space GmbH 2014-2018, provided under Copernicus by the European Union and ESA.
