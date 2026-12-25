# Adding another application behind the shared Caddy

For applications from other repositories on the same VPS. One Caddy (the `memes-edge` project) owns ports 80 and 443. An application
runs in Docker, **publishes no port**, joins the Docker network `edge-apps`, and is reached by its hostname. Nothing in this
repository changes when you add one.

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

Point a DNS `A` record (for example `blog.<domain>`) at the server **before** step 4, or Caddy cannot get a certificate. Without a
domain, `blog.<server-ip>.sslip.io` resolves to the server and gets a real certificate. Keep a hostname that contains the address out
of public repositories. Each application needs its own hostname.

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
blog.example.com {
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
curl -I https://blog.example.com/
```

The script validates the whole configuration with your file, installs it as `/srv/edge/sites.d/blog.caddy` and reloads Caddy. A
refused file changes nothing, and so does a file that names a hostname somebody else already serves. **Do not copy files into that
folder by hand**: a bad one stops Caddy at its next restart, and every site with it.

**Read a site file before installing it.** It becomes part of the proxy's configuration: it can forward to any container Caddy
reaches, the memes backends included, past the restrictions of the memes sites.

## More than one component

Separate hostnames are the simplest: one block each. To put a frontend and an API on one hostname, route by path:

```caddyfile
wiki.example.com {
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
admin.example.com {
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
- **Remove:** first `sudo bash ~/memes/deploy/prod/host/install-site.sh blog --remove`, then `docker compose down`.
- **List what is installed:** `ls /srv/edge/sites.d`.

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
