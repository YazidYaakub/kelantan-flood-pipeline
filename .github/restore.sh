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
  if ! grep -qx state.tar.gz <<< "$there"; then
    echo "No Forecasts have been saved yet"
    exit
  fi
  gh release download live --dir "$saved" --pattern state.tar.gz
  mkdir "$saved/state" && tar -C "$saved/state" -xzf "$saved/state.tar.gz"
  for part in forecasts model/log; do
    if [ -d "$saved/state/$part" ]; then mkdir -p "$out/$part" && cp -r "$saved/state/$part/." "$out/$part"; fi
  done
else
  gh release download live --dir "$saved" --pattern state.tar.gz --pattern rain.tar.gz \
    --pattern ground.tar --pattern largest.tar.gz --pattern "monsoon-$monsoon.tar.gz" \
    --pattern training_dataset.json
  gh release download dataset-v1 --dir "$saved" --pattern overture-kelantan.tar
  for file in state.tar.gz largest.tar.gz "monsoon-$monsoon.tar.gz"; do
    tar -C "$out" -xzf "$saved/$file"
  done
  tar -C "$out" -xf "$saved/ground.tar"
  cp "$saved/training_dataset.json" "$out"
  tar -C data -xzf "$saved/rain.tar.gz"
  tar -C data/overture -xf "$saved/overture-kelantan.tar"
fi

# Forecasts that will be scored soon or are shown on the page. Not every day has one.
have=$(gh release view "forecasts-$monsoon" --json assets --jq '.assets[].name' 2> /dev/null || true)
for day in $(uv run python -m flood wanted kelantan); do
  if grep -qx "$day.tar.gz" <<< "$have"; then
    gh release download "forecasts-$monsoon" --dir "$saved" --pattern "$day.tar.gz"
    tar -C "$out" -xzf "$saved/$day.tar.gz" --one-top-level=forecasts
  fi
done
rm -r "$saved"
