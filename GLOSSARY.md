# Glossary

**Monsoon**: one season's data, November to December of one year. The project covers 2024, 2025 and 2026.

**Pass**: all radar images of Kelantan taken in one satellite flyover on one date. A Pass belongs to one Direction.

**Direction**: whether the satellite was moving north or south. The same ground looks different from each, so Passes are only compared within one Direction.

**Dry image**: what the ground normally looks like from one Direction, made from Passes before the Monsoon of the same year.

**Flood map**: for one Pass, which Cells are flooded, dry or unknown.

**Unknown**: a Cell where radar cannot tell, such as steep slopes and ground hidden by trees or buildings, or where a Pass has no data. Water in plain sight there still counts as flooded. Unknown is never counted as dry.

**Permanent water**: rivers, lakes and sea that are there all year. Not flood.

**Cell**: one 10 m by 10 m square of the map. Every dataset is matched to the same Cells.

**Reached**: a building or a stretch of road with flooded Cells within 20 metres. An estimate. It does not mean damaged.

**Reference flood map**: the Copernicus Global Flood Monitoring (GFM) map for the same Pass. It uses the same satellite images, so agreement is a cross-check, not proof.

**Training dataset**: one row per Cell and Pass, saying whether it flooded, with facts about the Cell that were known before the Pass.

**Planted flood**: a made-up flood with a known answer, used in tests.
