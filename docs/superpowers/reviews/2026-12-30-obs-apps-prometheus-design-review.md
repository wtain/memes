# Review: a separate Prometheus for other applications (#340)

Self-review by the implementer. No independent review was run.

## Checked

- Every point of the design has a test in `tests/sync/test_prod_obs.py`, including two real Prometheus containers with the two real configurations.
- Both services started healthy from `obs/compose.yaml` under throwaway names, and application series were returned by the memes one.
- A memes query or panel never selects `job="apps"`, so none of them reads from `prometheus-apps`.

## Fixed

- The verify list of `docs/observability.md` still looked for application targets on the memes Prometheus.

## Accepted (design)

- A query over much application data can restart the memes Prometheus once.
- One application can stop the metrics of the other applications.

## Not verified

- Anything on the VPS; memory use with real application data; the upgrade steps of `deploy/prod/README.md`.
