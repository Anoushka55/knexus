# Fibre cut detection and traffic restoration (synthetic prototype)

Console screen: `/agents/aiops-sentry/console/fibre-cut`

All data is generated. Nothing here is real customer data.

## Run

From the repository root (same dependencies as the congestion use case):

    pip install -r usecases/predictive-congestion/requirements.txt
    python usecases/fibre-cut/restore.py

The script reuses the network generator and graph builder in `../predictive-congestion/pipeline.py`.
It writes `data/kg_relationships.csv`, `data/ontology_schema.csv` and `src/lib/aiops/fibre-cut-data.json`
(read by the screen).

## Steps

1. Port alarms arrive; some are lost, a few are false.
2. Each fibre segment is scored by how well its expected alarms match (one cut assumed).
3. Impact is traced in the graph: segment <- link <- circuit <- service <- customer.
4. 1:1 protected circuits (those carrying a Platinum service) switch by themselves.
5. The planner reroutes the rest, highest tier first, adding nothing above 80% of a link and keeping
   within the latency objective. What does not fit is listed for notification.
6. A person approves the reroutes. No device is configured.

This is graph reasoning with a probabilistic alarm model. No model is trained.

## Results (seed 42)

Cut located, right first answer: 96% with 10% of alarms lost, 88% with 25%, 74% with 40%, 48% with two
cuts at once. A simple count of alarming ports per segment scores the same for single cuts, so the
probability score adds a confidence figure, not accuracy.

Every one of 76 segments cut once: of affected circuits, 26% restored by protection, 65% restorable by
an approved reroute, 9% not restorable for lack of capacity. Links over 100%: 2 with this method (both
from protection switching during a surge), 117 with shortest-path rerouting and no capacity check.

## Limits

- Test alarms are drawn from the same model the scorer assumes, which flatters it.
- Interface and card faults are not modelled.
- Restoration time is not measured; no claim is made for "under 60 seconds".
- "More than 90% automated recovery" is not met here: protection alone restores 26%, and 91% needs
  the reroutes to be approved.
- Spare capacity is a generator assumption and drives the restoration shares.
