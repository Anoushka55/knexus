# Predictive congestion and SLA protection (synthetic PoC)

Everything here is generated. There is no real customer data, and results do not show how the
model would perform on a real network.

## Run
```
pip install numpy scikit-learn
python usecases/predictive-congestion/pipeline.py                      # about 1-2 minutes
python usecases/predictive-congestion/pipeline.py --export-telemetry   # also writes the raw series (large)
```
It rewrites `data/ontology_schema.csv`, `data/kg_relationships.csv` and
`src/lib/aiops/congestion-data.json`, which the console screen reads
(`/agents/aiops-sentry/console/congestion`).

## Design choices a reviewer should know
- **Data:** 12 PoPs, 24 links (48 directed interfaces), 600 circuits, 900 services, 84 days at 1 minute.
- **Episode:** utilisation at 80% or more together with a delay or loss breach, in 5 of 10 minutes.
- **Split by time:** weeks 1-8 train, 9-10 tune and calibrate, 11-12 test.
- **Label:** an episode starts in the next 30 minutes. A detection counts only if the first alert was at
  least 15 minutes early. This label beat "15 to 30 minutes ahead" on the validation weeks.
- **Predictable:** every episode except those caused by an injected step change.
- **What-if:** moves whole circuits to a risk-diverse path, keeping every link at or below 75%.

## Limits
- The simulator decides what is predictable, so the scores partly reflect how it was written.
- The test has few episodes; read the intervals, not just the point values. The intervals treat episodes
  as independent, so they are optimistic.
- The before and after figures for moves come from the same simulator, with approval assumed in 3 minutes.
- No graph neural network, streaming telemetry, controller integration or drift monitoring yet.
- Link delay here is queuing delay only, and latency and loss are functions of utilisation.

## Compared with the reference workbook
Same idea and largely the same class names. Added `LOCATED_AT`, `PART_OF` and `ENDS_ON` to the schema,
kept SLAs on the service, and left out SD-WAN tunnels, which this use case does not exercise yet.
