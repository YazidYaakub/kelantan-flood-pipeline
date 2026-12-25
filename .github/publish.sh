#!/bin/bash
# Puts a run's outputs in the "live" release, which the web page is built from.
# Stops if the checker finds anything wrong, so the page keeps its last good results.
set -euo pipefail
out=${1:?folder with the outputs}
uv run python -m flood.checker "$out/results.json"

packed=$(mktemp -d)
cp "$out"/{results.json,training_dataset.json,training_dataset.parquet} "$packed"
tar -C "$out" -czf "$packed/flood-maps.tar.gz" flood_map
tar -C "$out" -czf "$packed/reached.tar.gz" flood_area reached_buildings reached_roads
tar -C "$out" -czf "$packed/passes.tar.gz" passes too_small seconds
tar -C data --exclude="*.backup.parquet" -czf "$packed/rain.tar.gz" rain
tar -C site -czf "$packed/page-data.tar.gz" data
ls -lh "$packed"

if ! gh release view live > /dev/null 2>&1; then
  gh release create live --prerelease --title "Latest results" --notes-file .github/dataset-notes.md
fi
gh release upload live "$packed"/* --clobber
