# Adding another application behind the shared Caddy

For applications from other repositories on the same VPS. One Caddy (the `memes-edge` project) owns ports 80 and 443. An application
runs in Docker, **publishes no port**, joins the Docker network `edge-apps`, and is reached by its hostname. Nothing in this
repository changes when you add one.

The edge and monitoring are expected to move to their own repository later: see [shared-infra.md](../../../docs/shared-infra.md).

```
internet ── 80/443 ── Caddy ──┬── memes-edge network ── memes backends
                              └── edge-apps network ─┬─ blog-web:8000
                                                     ├─ wiki-web:3000
                                                     └─ wiki-api:8000
```

Two applications may both listen on port 8000: each container has its own address, and Caddy picks one by name. You never have to
allocate ports.

In the steps below the application is called `blog`. Replace `<vps>` with the server's address and `<admin>` with your ssh login.

## 1. Pick the hostname

Give each application its own subdomain, for example `blog.ramiz.fyi`. In Cloudflare add an `A` record `blog` pointing at the
server, with the proxy **off** ("DNS only"), **before** step 4, or Caddy cannot get a certificate. The names `metal`, `general` and
`it` are taken by the memes environments.

## 2. The application's compose file

In the application's repository:

```yaml
name: blog

services:
  blog-web:                       # start every service name that joins edge-apps with the application's name
    image: blog:1.0
    restart: unless-stopped
    mem_limit: 256m
    networks:
      default: {}
      edge-apps: {}
    # no "ports:"

  blog-db:                        # databases and workers stay off edge-apps
    image: postgres:18
    restart: unless-stopped
    # ... volume and environment

networks:
  edge-apps:
    external: true
```

- **The service name is the name Caddy uses, and it is shared by the whole server.** Two applications that both call a service `web`
  would receive each other's requests, so write `blog-web`, not `web`.
- **Never use `api-metal`, `api-general`, `api-it` or `metrics-*`**: Caddy would send memes traffic to your container.
- Never join `memes-edge`.
- The app must listen on `0.0.0.0` inside its container, not on `127.0.0.1`.
- The application serves its own static files; the edge mounts nothing from it. For a static site, use an image that contains both a
  small web server and the files.
- A program that runs directly on the server, outside Docker, cannot be reached this way. Put it in a container.

## 3. Put it on the server and start it

Get the compose file and the image onto the server in whatever way suits the repository. Two common ones:

```bash
# build on the server
ssh <admin>@<vps>
git clone <repository-url> blog && cd blog && docker compose up -d --build

# or build on your workstation and copy the image
docker save blog:1.0 | gzip | ssh <admin>@<vps> 'gunzip | docker load'
scp compose.yaml <admin>@<vps>:blog/compose.yaml
ssh <admin>@<vps> 'cd blog && docker compose up -d'
```

Check that Caddy can reach it:

```bash
docker exec memes-edge-caddy-1 wget -qO- http://blog-web:8000/
```

## 4. Write the site file and install it

Keep `blog.caddy` in the application's repository:

```caddyfile
blog.ramiz.fyi {
	import quiet_log
	encode zstd gzip
	reverse_proxy blog-web:8000
}
```

`import quiet_log` turns on an access log that records the path but no query string, header or client address. Leave it out for no
access log.

Copy the file to the server and install it with the script in the server's copy of `deploy/prod` (here `~/memes/deploy/prod`):

```bash
scp blog.caddy <admin>@<vps>:blog.caddy
ssh -t <admin>@<vps> 'sudo bash ~/memes/deploy/prod/host/install-site.sh blog ~/blog.caddy'
curl -I https://blog.ramiz.fyi/
```

The script validates the whole configuration with your file, installs it as `/srv/edge/sites.d/blog.caddy` and reloads Caddy. A
refused file changes nothing, and so does a file that names a hostname somebody else already serves. **Do not copy files into that
folder by hand**: a bad one stops Caddy at its next restart, and every site with it.

**Read a site file before installing it.** It becomes part of the proxy's configuration: it can forward to any container Caddy
reaches, the memes backends included, past the restrictions of the memes sites.

## Metrics in the monitoring stack (optional)

The host runs a Prometheus (project `memes-obs`, see `../../../docs/observability.md`), and it can scrape your application too.
Nothing in this repository changes: you add one small file on the server.

```
prometheus-apps ── memes-edge ──> Caddy :9181 ── edge-apps ──> blog-web:8000/metrics
```

Applications have a Prometheus of their own (`prometheus-apps`), apart from the one of the memes metrics. It is not on your
network, because it has no password: it asks Caddy, and Caddy asks your container. You query your series through the memes
Prometheus, which reads them from it.

### 1. Serve the metrics

Serve the Prometheus text format over plain HTTP at a path ending in `/metrics`, with any client library (`prometheus_client` for
Python, `prom-client` for Node, `promhttp` for Go). The container must be on network `edge-apps`, listen on `0.0.0.0`, and be
named after your application (section 2). An application without a website does the same: join `edge-apps`, skip the site file.

- **No private data.** No user names, emails, addresses, ids, search text or file names in a metric name, label or value. Use
  labels with a small fixed set of values (route templates, not paths). The metrics are kept for 30 days.
- **Answer 200 directly.** Redirects are not followed: `/metrics` must not send the scrape on to `/metrics/` (FastAPI's
  `app.mount("/metrics", ...)` does; use a route instead). The request arrives with the host name `blog-web:8000`, so add that
  name if your framework checks it (Django `ALLOWED_HOSTS`, `TrustedHostMiddleware`).
- **Keep it off your public site.** A `reverse_proxy` of the whole site also publishes `/metrics` to the internet. The safest
  way is a second port that no site file forwards to (for example 9100). Otherwise put this in your site file, before the other
  `handle` blocks (a plain `respond` line does nothing in a site that uses `handle`):

  ```caddyfile
  	@metrics path /metrics* /api/metrics*
  	handle @metrics {
  		respond 404
  	}
  ```

  In a site with `handle` blocks this works as written. A site with a bare `reverse_proxy` line must wrap it in `handle { }`.
  List every public path that reaches the endpoint: a prefix such as `/api/`, or your own metrics path. Check from outside,
  expecting 404: `curl -I https://blog.example.com/metrics`.

### 2. Register the target

Keep `blog.metrics.yml` in your repository:

```yaml
- targets: ["blog-web:8000"]        # service name and port on edge-apps
  labels: {app: blog}
```

Copy it to the server (the folder is created by `host/setup-host.sh`):

```bash
scp blog.metrics.yml <admin>@<vps>:blog.metrics.yml
ssh -t <admin>@<vps> 'sudo install -m 0644 blog.metrics.yml /srv/obs/apps.d/blog.yml'
```

`prometheus-apps` reads the folder while it runs: no restart. The file name must end in `.yml`. Several containers are several entries
under `targets`. For another path than `/metrics`, add the label `__metrics_path__: /internal/metrics` (it must still end in
`/metrics`).

### 3. Check it

```bash
ssh <admin>@<vps> "curl -s 'http://127.0.0.1:9090/api/v1/query?query=up%7Bjob%3D%22apps%22%7D'"
```

One result per target, value `"1"`. In Grafana (Explore), your series have `job="apps"`, `instance="blog-web:8000"` and your
`app` label. **Every selector must contain `job="apps"`**, exactly like that: `{job="apps", app="blog"}` or
`rate(http_requests_total{job="apps"}[5m])`. Without it the result is empty, and Grafana does not suggest your metric names or
labels. There is no ready-made dashboard for them.

### Limits

- Per target and scrape: at most 1000 samples, 2 MB, 30 labels a series, 200 characters a label name and 500 a label value. A page
  over a limit fails as a whole (`up` is 0). Scrapes run every 15 s; a target file cannot
  change that, the scheme (http) or add query parameters.
- All applications share the memory (200 MB) and the 1 GB of storage of `prometheus-apps`. **Label values that keep changing
  (ids, timestamps) use it up, whatever the limits above: it is then killed and restarted again and again, and the metrics of
  every application stop** (the memes metrics go on). A query over such data can restart the memes Prometheus once. Remove the
  target file, then restart `prometheus-apps`; if it still dies, delete its volume (`memes-obs_prometheus_apps_data`).
- The label `env` is reserved for the memes environments and is removed from your targets and samples.
- The relay refuses a name with a dot, `localhost`, `caddy`, `backend`, `metrics`, `prometheus`, `prometheus-apps`, names starting with `api-`,
  `metrics-` or `memes-`, and container ids. Do not give your service one of these names.
- Only the monitoring stack can use the relay. Applications can neither call it nor read either Prometheus.

### Remove, or when `up` is 0

Remove with `sudo rm /srv/obs/apps.d/blog.yml`; do this too when you remove the application. For a target that is down, look at the container, its network, the port, the path,
and that it does not listen on `127.0.0.1` only. A file Prometheus cannot read is reported by
`docker logs memes-obs-prometheus-apps-1`; the other targets keep being scraped.

## Alerts (optional)

Problems go to the owner's Telegram through the monitoring stack. An application registered for metrics already gets
`ApplicationDown` when most scrapes of its target fail over 10 minutes, and `ApplicationRestarting` when it exposes
`process_start_time_seconds` and starts again 3 times in 15 minutes; for that it needs nothing more. An application that has such
alerts of its own drops them when it moves here, or every outage is reported twice.

Rules of your own go into one file in your repository, for example `blog.rules.yml`:

```yaml
groups:
  - name: blog
    rules:
      - alert: BlogErrors
        expr: sum(rate(http_requests_total{job="apps", app="blog", status="500"}[10m])) > 0.1
        for: 10m
        labels: {app: blog, severity: warning}
        annotations:
          summary: "the blog answers with errors"
          description: "More than one error every 10 seconds for 10 minutes."
```

- Every alert needs `app: <your application>` and `severity: critical` or `warning`. The name `Watchdog` is reserved.
- Your series are in `prometheus-apps` with `job="apps"` and the labels of your target file; rules see only the series of
  applications.
- `summary` and `description` are sent to Telegram: no user names, addresses, ids or other private text.
- Test your rules before you install them: `promtool test rules`, in the image
  `docker run --rm -v "$PWD:/r:ro" --entrypoint promtool prom/prometheus:v3.5.0 test rules /r/blog.rules.test.yml`.

Install it (the script checks the file, reloads, and puts the previous state back if the reload fails):

```bash
scp blog.rules.yml <admin>@<vps>:blog.rules.yml
ssh -t <admin>@<vps> 'sudo bash ~/memes/deploy/prod/host/install-rules.sh blog blog.rules.yml'
```

Do not copy files into `/srv/obs/rules.d` by hand. Remove with `install-rules.sh blog --remove`.

### A scheduled job

A nightly job is watched by a heartbeat, not by a rule: create a check in the heartbeat service for it, request its URL after a
successful run and `<url>/fail` after a failed one. Keep the URL in a file only root reads, and hand it to `curl` on standard
input so that it does not show in the process list:

```bash
printf 'url = "%s"\n' "$(cat /etc/blog/heartbeat-url)" | curl -fsS -m 10 --retry 3 -o /dev/null -K -
```

A job that stops running is reported when the ping does not come. Scripts do not send alerts to Alertmanager.

## More than one component

Separate hostnames are the simplest: one block each. To put a frontend and an API on one hostname, route by path:

```caddyfile
wiki.ramiz.fyi {
	encode zstd gzip
	handle /api/* {
		reverse_proxy wiki-api:8000     # receives /api/...
	}
	handle {
		reverse_proxy wiki-web:3000     # everything else
	}
}
```

Use `handle_path /api/* { ... }` instead if the API expects the paths without `/api`. Both services join `edge-apps`.

## A password in front of a site

```bash
docker exec -it memes-edge-caddy-1 caddy hash-password     # type the password, copy the hash
```

```caddyfile
admin.ramiz.fyi {
	basic_auth {
		yourname <hash>
	}
	reverse_proxy blog-admin:8000
}
```

Do not commit the hash to a public repository.

## Update and remove

- **New version of the application:** `docker compose up -d` in its folder. The site file stays as it is.
- **Changed site file:** run the same install command again.
- **Remove:** first `sudo bash ~/memes/deploy/prod/host/install-site.sh blog --remove`, then `docker compose down`, `sudo rm /srv/obs/apps.d/blog.yml` if you registered metrics, and `install-rules.sh blog --remove` if you installed rules.
- **List what is installed:** `ls /srv/edge/sites.d`, `ls /srv/obs/apps.d` and `ls /srv/obs/rules.d`.

## When something is wrong

| What you see | Likely cause |
|---|---|
| `502 Bad Gateway` | the container is down, not on `edge-apps`, the name or port in the site file is wrong, or the app listens on `127.0.0.1` |
| Certificate error in the browser | the hostname does not resolve to the server yet; fix DNS and wait, or see `docker logs memes-edge-caddy-1` |
| `refused: ... is already served` | another site has that hostname |
| `refused: ... does not validate` | a mistake in the site file; the lines above the message name it |

## What every site gets from the edge

- The global settings: 16 KB of request headers, 10 s to send them, 30 s for the body, **60 s to write the response** (long
  downloads and streams are cut), 2 min idle.
- Errors of the proxy are logged without the query string, headers or client address.
- The server has 8 GB of memory for everything. Give each service a `mem_limit`, so that one application cannot starve the rest.
