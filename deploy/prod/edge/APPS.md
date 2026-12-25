# Putting another application behind the edge Caddy

For applications from other repositories on the same VPS. Caddy owns ports 80 and 443; an application runs in Docker, publishes no
port and is reached by its hostname.

## 1. Compose file of the application

```yaml
services:
  web:
    image: blog:1.0
    restart: unless-stopped
    networks:
      default: {}
      edge-apps:
        aliases: [blog-web]   # unique on the VPS; Caddy reaches the service by this name
    # no "ports:"

networks:
  edge-apps:
    external: true
```

- Only the service Caddy talks to joins `edge-apps`. Databases and workers stay on the project's own network.
- Never join `memes-edge`.
- Name the alias after the application. **Never use `api-metal`, `api-general`, `api-it` or `metrics-*`**: Caddy is on both
  networks, and a second container with such a name would receive memes traffic.
- The application serves its own static files; the edge mounts nothing from it.

## 2. Site file

```caddyfile
blog.example.com {
	encode zstd gzip
	reverse_proxy blog-web:8000
}
```

The DNS name must point at the VPS before the file is installed, or Caddy cannot get a certificate.

## 3. Install

Copy the site file to the VPS, then, from the `deploy/prod` directory there:

```
sudo host/install-site.sh blog blog.caddy      # add or replace
sudo host/install-site.sh blog --remove
```

The script validates the whole configuration with the new file, installs it as `/srv/edge/sites.d/blog.caddy` and reloads Caddy. A
refused file changes nothing. A file that names a hostname already served (memes or another application), with any
scheme, port or path, is refused. **Do not copy files into the folder by hand**: a bad one stops Caddy at its next restart, and every
site with it.

**Read a site file before installing it.** It becomes part of the proxy's configuration: it can forward to any container Caddy
reaches, the memes backends included, past the restrictions of the memes sites.

## What a site gets from the edge

- The global settings: 16 KB of request headers, 10 s to send them, 30 s for the body, **60 s to write the response** (long
  downloads and streams are cut), 2 min idle.
- Errors of the proxy are logged without the query string, headers or client address.
- No access log, unless the site block says `import quiet_log` (path only; it goes to the same file as the memes sites).
