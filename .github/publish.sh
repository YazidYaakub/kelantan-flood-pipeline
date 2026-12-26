#!/bin/bash
# Puts a run's outputs in the "live" release, which the web page and the next run start from.
# Stops if the checker finds anything wrong, so the page keeps its last good results.
# "full" after the folder publishes every Monsoon and the ground too, not only what changed.
set -euo pipefail
out=${1:?folder with the outputs}
how=${2:-daily}
monsoon=${MONSOON:?the Monsoon being followed}
uv run python -m flood.checker "$out/results.json"

release() { # name, title, notes
  gh release view "$1" > /dev/null 2>&1 || gh release create "$1" --prerelease --title "$2" --notes "$3"
}

packed=$(mktemp -d)
cp "$out"/results.json "$packed"
tar -C site -czf "$packed/page-data.tar.gz" data
# What the next run needs to know. Pictures of Forecasts are in their own release.
(cd "$out" && find passes too_small seconds matched model look_back forecasts/*/record.json -type f \
  | tar -czf "$packed/state.tar.gz" -T -)
tar -C data --exclude="*.backup.parquet" -czf "$packed/rain.tar.gz" rain
if [ "$how" = full ] || [ -n "${NEW_PASS:-}" ]; then
  cp "$out"/training_dataset.{json,parquet} "$packed"
  tar -C "$out" -cf "$packed/samples.tar" samples
  # Everything found in one Monsoon. The older ones only change in a full run.
  for f in "$out"/too_small/*-north.json; do
    year=$(basename "$f" -north.json)
    if [ "$how" != full ] && [ "$year" != "$monsoon" ]; then continue; fi
    (cd "$out" && for d in flood_map nearby signal flood_area reached_buildings reached_roads; do
      find "$d" -type f \( -name "$year-1[12]-*" -o -name "$((year + 1))-0[123]-*" \)
    done | tar -czf "$packed/monsoon-$year.tar.gz" -T -)
  done
fi
if [ "$how" = full ]; then
  tar -C "$out" -cf "$packed/history.tar" history counts
  for f in "$out"/land/*.tif; do # one by one, as together they are too big for GitHub
    name=$(basename "$f" .tif)
    tar -C "$out" -cf "$packed/land-$name.tar" "land/$name.tif"
  done
  # The largest flood of each earlier Monsoon, for the Replay.
  (cd "$out" && python3 -c "
import json
r = json.load(open('results.json'))
best = {}
for p in r['passes']:
    if not p['partial'] and (p['monsoon'] not in best or p['hectares']['flooded'] > best[p['monsoon']]['hectares']['flooded']):
        best[p['monsoon']] = p
print('\n'.join(f'flood_map/{p[\"day\"]}.tif' for p in best.values()))" | tar -czf "$packed/largest.tar.gz" -T -)
fi
ls -lh "$packed"
big=$(find "$packed" -size +2000M)
if [ -n "$big" ]; then
  echo "GitHub takes files up to 2 GB: $big"
  exit 1
fi

# A Forecast is uploaded once, before the results. An upload never replaces an older one.
release "forecasts-$monsoon" "Forecasts of the $monsoon monsoon" \
  "One file for each day, saved before the flood came or not. None is ever replaced."
saved=$(gh release view "forecasts-$monsoon" --json assets --jq '.assets[].name')
for folder in "$out"/forecasts/*/; do
  day=$(basename "$folder")
  if [ -f "$folder/chance-1.tif" ] && ! grep -qx "$day.tar.gz" <<< "$saved"; then
    tar -C "$out/forecasts" -czf "/tmp/$day.tar.gz" "$day"
    gh release upload "forecasts-$monsoon" "/tmp/$day.tar.gz"
  fi
done

release live "Latest results" "$(cat .github/dataset-notes.md)"
gh release edit live --notes-file .github/dataset-notes.md > /dev/null
gh release upload live "$packed"/* --clobber
