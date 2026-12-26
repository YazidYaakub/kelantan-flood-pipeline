#!/bin/bash
# Brings back what earlier runs saved, so that a run only adds to it.
# With "forecasts" after the folder: only the Forecasts and what was learned from each Pass. A
# full run makes everything else again, but these cannot be made twice.
set -euo pipefail
out=${1:?folder for the outputs}
what=${2:-everything}
monsoon=${MONSOON:?the Monsoon being followed}
saved=$(mktemp -d)
mkdir -p "$out" data/overture

if [ "$what" = forecasts ]; then
  there=$(gh release view live --json assets --jq '.assets[].name') # stops here if GitHub fails
  if grep -qx state.tar.gz <<< "$there"; then
    gh release download live --dir "$saved" --pattern state.tar.gz
    mkdir "$saved/state" && tar -C "$saved/state" -xzf "$saved/state.tar.gz"
    for part in forecasts model/log; do
      if [ -d "$saved/state/$part" ]; then mkdir -p "$out/$part" && cp -r "$saved/state/$part/." "$out/$part"; fi
    done
  fi
else
  gh release download live --dir "$saved" --pattern state.tar.gz --pattern rain.tar.gz \
    --pattern history.tar --pattern "land-*.tar" --pattern largest.tar.gz --pattern "monsoon-$monsoon.tar.gz" \
    --pattern training_dataset.json
  gh release download dataset-v1 --dir "$saved" --pattern overture-kelantan.tar
  for file in state.tar.gz largest.tar.gz "monsoon-$monsoon.tar.gz"; do
    tar -C "$out" -xzf "$saved/$file"
  done
  for file in "$saved"/history.tar "$saved"/land-*.tar; do tar -C "$out" -xf "$file"; done
  cp "$saved/training_dataset.json" "$out"
  tar -C data -xzf "$saved/rain.tar.gz"
  tar -C data/overture -xf "$saved/overture-kelantan.tar"
fi

# The flood risk map is made once a year, and only carried along to the page here.
if gh release view live --json assets --jq '.assets[].name' | grep -qx risk.tar.gz; then
  gh release download live --dir "$saved" --pattern risk.tar.gz
  tar -C "$out" -xzf "$saved/risk.tar.gz"
fi

have=$(gh release view "forecasts-$monsoon" --json assets --jq '.assets[].name' 2> /dev/null || true)
fetch() { # one Forecast, with its pictures
  if [ -f "$out/forecasts/$1/chance-1.tif" ]; then return; fi
  gh release download "forecasts-$monsoon" --dir "$saved" --pattern "$1.tar.gz"
  mkdir -p "$out/forecasts" && tar -C "$out/forecasts" -xzf "$saved/$1.tar.gz"
}
# Forecasts published by a run that stopped before it could publish the rest.
for file in $have; do
  day=${file%.tar.gz}
  if [ ! -f "$out/forecasts/$day/record.json" ]; then fetch "$day"; fi
done
# Forecasts that will be scored soon or are shown on the page. Not every day has one.
for day in $(uv run python -m flood wanted kelantan); do
  if grep -qx "$day.tar.gz" <<< "$have"; then fetch "$day"; fi
done
rm -r "$saved"
