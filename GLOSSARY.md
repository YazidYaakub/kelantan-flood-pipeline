# Glossary

**Monsoon**: one flood season, from November to the end of March, named after the year it starts in. The Monsoons of 2017 to 2026 are covered.

**Pass**: all radar images of Kelantan taken in one satellite flyover on one date. A Pass belongs to one Direction.

**Direction**: whether the satellite was moving north or south. The same ground looks different from each, so Passes are only compared within one Direction.

**Dry image**: what the ground normally looks like from one Direction, made from Passes in the August to October before the Monsoon.

**Partial pass**: a Pass that covers less than 95% of Kelantan. It is listed, but not mapped or counted.

**Flood map**: for one Pass, which Cells are flooded, dry or unknown. It says where the water was, never where it will be.

**Unknown**: a Cell where radar cannot tell, such as steep slopes and ground hidden by trees or buildings, or where a Pass has no data. Water in plain sight there still counts as flooded. Unknown is never counted as dry.

**Permanent water**: rivers, lakes and sea that are there all year. Not flood.

**Cell**: one 10 m by 10 m square of the map. Every dataset is matched to the same Cells.

**Reached**: a building or a stretch of road with flooded Cells within 20 metres. An estimate. It does not mean damaged.

**Reference flood map**: the Copernicus Global Flood Monitoring (GFM) map for the same Pass. It uses the same satellite images, so agreement is a cross-check, not proof.

**Training dataset**: a sample of the Cells of every Pass, saying whether each flooded, with what was known 1, 2 and 3 days before.

**Issue day**: the day a Forecast is made. It uses only Passes and rain from before that day, and the newest rain forecast there is when it is made.

**Lead**: how many days ahead a Forecast looks: 1, 2 or 3.

**Very wet week**: seven days in which at least 150 mm of rain fell on average over Kelantan.

**Susceptibility**: how likely a Cell is to be under water when a Pass follows a Very wet week, judged from the land and its usual rain, not from past floods. It says where, on no particular date.

**Flood risk map**: Susceptibility together with the buildings and roads that stand there.

**Unchecked ground**: Cells where radar cannot tell, so their Susceptibility is an estimate that no Pass can confirm. Shown and counted apart.

**Forecast**: for one Issue day and Lead, how likely each Cell is to be flooded on that day. It is saved once and never changed. It is an experiment, not a warning.

**Model in use**: the model today's Forecast is made with.

**Waiting model**: the newest model, trained after the latest Pass. It replaces the Model in use only if it was better over five Passes.

**Replay**: a recorded run played back step by step, with the times and counts it really had.

**Daily run**: the automatic work of each day: look for new Passes, learn from them, and make the Forecast. It publishes only what the checker accepts.

**Planted flood**: a made-up flood with a known answer, used in tests.
