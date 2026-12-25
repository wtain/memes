# Shared edge Caddy for other applications, and VPS bring-up without a domain

Status: implementation
Plan: [shared edge and bring-up](../plans/2026-12-25-shared-edge.md)
Originates from: [environment data sync, P5](2026-11-12-environment-data-sync/2026-11-12-p5-prod-provisioning-and-hardening-design.md)

## Intent

The VPS runs metal, general and it, and also applications from the owner's other repositories. One Caddy owns ports 80 and 443 for all of them.
There is no domain yet, and the bring-up should not wait for one.

## Goals

- An application from another repository goes online without any change to this repository.
- A broken or hostile site file of another application is caught before it can take the other sites down.
- Other applications cannot reach the memes backends or Prometheus directly.
- Everything in `docs/sync/vps-first-rollout.md` that does not need a domain can be done now.

## Non-goals

- A separate infrastructure repository (approach B, possible later).
- Applications that run outside Docker, or a public port per application.
- Serving another application's static files from the edge Caddy. An application serves its own files from its container.
- Isolating the other applications from each other.

## Approaches

| | How | Trade-off |
|---|---|---|
| **A. Caddy stays in this repository (chosen)** | It imports one site file per application from a folder on the VPS. | Least work; the log privacy tests keep covering the real Caddyfile. Other applications depend on a folder this repository creates. |
| B. Separate edge repository | Caddy and host setup move out; memes adds a site file like any other application. | Clearer ownership; another repository, and files and tests to split. |
| C. Discovery from Docker labels | caddy-docker-proxy. | Rejected: the internet-facing proxy would need the Docker socket, which is control of the server. |

The owner picked A on 2026-12-25.

## Design

- **Folder:** `/srv/edge/sites.d/` on the VPS (root-owned), mounted read-only into Caddy. `edge/Caddyfile` ends with an import of `*.caddy` from it.
  An empty folder is valid.
- **Network:** a second external Docker network `edge-apps` (`172.30.1.0/24`). Caddy joins it and `memes-edge`. Other applications join
  `edge-apps` only, under a unique network alias, and publish no port. They do not join `memes-edge`: the backends trust forwarded client
  addresses from it, and Prometheus on it has no authentication.
- **Install:** `install-site.sh <app> <file>` (root) validates the whole configuration with the candidate file in place, then copies it to
  `sites.d/<app>.caddy` and reloads Caddy. A failed validation changes nothing. `install-site.sh <app> --remove` takes a site out. Copying a
  file by hand is not supported: a bad file stops Caddy at its next restart, and every site with it.
- **Creation:** `setup-host.sh` creates the folder and the network.
- **What an application inherits:** the global settings of the Caddyfile (header size and timeouts, the filtered default logger, metrics).
  Its access log is off unless it imports `quiet_log`. The 60 s write timeout limits long downloads and streams.
- **Guide:** a short page in `deploy/prod/` for the other repositories: a site file example, a compose network example, the install command.
- **Tests:** extend `tests/sync/test_prod_compose.py` and `tests/sync/test_prod_caddy_container.py` for the import, the networks, an empty
  folder and a rejected site file.

## Bring-up without a domain

1. Host hardening (runbook section 4). Added: a 4 GB swap file, because the server has 4 GB of RAM and no swap.
2. `it` only at first. Memory use is measured before `general` and `metal` are added.
3. Hostnames: a domain is preferred. Until then, names under `sslip.io` (a third-party DNS service that resolves a name to the address inside it).
4. Google sign-in waits for a domain. The three sign-in values get placeholders (compose refuses to start without them), except
   `AUTH_STATE_SECRET`, which is real from the start. Nobody can sign in during this time.
5. Edge, database, migrate, backend, web build, first seed: the runbook as written.

The repository is public, so a stopgap hostname that contains the server address is not committed. It stays in `env/edge.prod.env` on the VPS.
The committed `cors.origins` keeps its placeholder until there is a domain, so the browser app is not expected to work before then. The data sync
needs `sync.prod.api_url`, which can be set in an uncommitted local change; whether the sync accepts that is to be checked at the first seed.

## Who does what

The agent may use the owner's admin ssh login for this setup. The owner runs the commands that need `sudo` and types every secret.

## Left to the builder

File names inside `deploy/prod/`, how `install-site.sh` builds the temporary configuration it validates, and the wording of the guide.
