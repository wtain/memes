# Review: shared alerting (#363)

Spec: `../specs/2026-12-31-shared-alerting-design.md`. One independent review of the branch (2027-01-01), one fix pass.

## Fixed (each with a test that failed first)

- A backup ended by a signal (systemd's timeout) pinged the success URL.
- `BackendDown` could not fire: the target is the metrics sidecar, which answers without the backend. It now also fires when
  the backend's own health check stops showing in the counters.
- The health checks counted as requests in `BackendErrors`, so two errors on a quiet backend were an alert.
- `install-rules.sh` reloaded with `docker kill --signal HUP`, after which Docker no longer restarts the container.
- Alertmanager wrote the bot token into its log on a failed Telegram call.
- Alerts of `prometheus-apps` that could not be delivered went unnoticed (`PrometheusAlertsNotDelivered`).
- node-exporter ran as the user that owns the secrets and sees the host filesystem.
- The first-start steps of `memes-obs` did not mention the secret files.

## Not fixed (minor)

- node-exporter reports `/etc/hosts` and `/etc/hostname` as disks of their own, so a full Docker disk is listed several times in
  one disk alert.
- `backup.sh` says the same for an absent and a malformed heartbeat URL file, and hides the error of `curl`.

## Only the VPS can show

Real Telegram, heartbeat and uptime services; Alertmanager under its 64 MB limit; `prometheus-apps` restarting after a reload
and a crash.
