#!/bin/bash
# Puts the flood risk map in the "live" release: for readers, for the daily run, which only
# carries it to the web page, and for next year, when it is tested on a monsoon it has not seen.
set -euo pipefail
out=${1:?folder with the outputs}
uv run python -m flood.checker "$out/results.json"
packed=$(mktemp -d)
cp "$out/risk/levels.tif" "$packed/flood-risk-map.tif"
cp "$out/risk/rows.parquet" "$packed/flood-risk-training-rows.parquet"
python3 - "$out/risk/summary.json" > "$packed/flood-risk-by-district.csv" << 'EOF'
import json, sys
stands = json.load(open(sys.argv[1]))["stands"]
print("district,risk,ground,buildings,road_km")
for level, parts in stands.items():
    for ground, its in parts.items():
        for name, d in its["districts"].items():
            print(f"{name},{level},{ground},{d['buildings']},{d['road_km']}")
EOF
tar -C "$out" -czf "$packed/risk.tar.gz" risk/levels.tif risk/summary.json risk/choice.json risk/tests.json
tar -C "$out" -cf "$packed/risk-next-year.tar" risk/chance.tif risk/height.tif risk/model.joblib
ls -lh "$packed"
gh release upload live "$packed"/* --clobber
