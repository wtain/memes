# Review: monitoring stack environments and application metrics (#330)

One whole-branch review by a subagent (reading only). No way found for an application to reach the relay, `:9180` or
Prometheus directly. All five findings were fixed, each with a test:

1. Prometheus followed an application's redirect, past every rule of the relay: `follow_redirects: false`.
2. The `respond /metrics* 404` advice in `APPS.md` did nothing in a site with `handle` blocks: replaced by a `handle` block.
3. `sample_limit` alone did not bound memory: `body_size_limit` and label limits.
4. A down application showed as memes Caddy 5xx errors: the relay server is named and left out of the panel; removal of the
   target file is documented.
5. The application received `Host: caddy:9181`: the relay sends the upstream's own name.

Accepted: label values that keep changing still fill the shared storage (stated in `APPS.md`, "Limits").
Not verified: nothing was run on the VPS; see "Verify on a real VPS" in `docs/observability.md`.
