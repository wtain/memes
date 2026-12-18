"""Proof on the pinned Caddy image (A0, ruling R3): the staging sites never send Strict-Transport-Security (HSTS for `localhost` would
force https on the always-on dev frontends at localhost:5173-5175), while the prod Caddyfile, with the same shared snippet, still does.
Needs a docker daemon and the pinned image; skipped otherwise. Throwaway containers a0-hsts-*, loopback ports chosen by docker."""
import os
import ssl
import subprocess
import time
import urllib.error
import urllib.request
import uuid
from pathlib import Path

import pytest

from tests.sync.caddy_helpers import caddy_mounts
from tests.sync.test_prod_caddy_container import IMAGE, _docker_ok

ROOT = Path(__file__).resolve().parents[2]
STAGING_CADDYFILE = ROOT / "deploy" / "staging" / "edge" / "Caddyfile"
SNIPPETS = ROOT / "deploy" / "prod" / "edge" / "snippets.caddy"
ENV = {**os.environ, "MSYS_NO_PATHCONV": "1"}

pytestmark = [pytest.mark.docker, pytest.mark.skipif(not (IMAGE and _docker_ok()), reason="needs docker and the pinned caddy image")]


def _start(name, args, port):
    run = subprocess.run(["docker", "run", "-d", "--name", name, "-p", f"127.0.0.1::{port}", *args, IMAGE],
                         capture_output=True, text=True, env=ENV)
    if run.returncode != 0:
        pytest.skip("cannot start the pinned caddy image here: " + run.stderr[-200:])
    for _ in range(30):
        out = subprocess.run(["docker", "port", name, f"{port}/tcp"], capture_output=True, text=True).stdout.strip()
        if out:
            return out.splitlines()[0].rsplit(":", 1)[1]
        time.sleep(0.3)
    pytest.fail("no published port")


def _get(url, context=None):
    for _ in range(20):  # Caddy may still be issuing its local certificate
        try:
            return urllib.request.urlopen(url, timeout=10, context=context)
        except urllib.error.HTTPError as err:
            return err
        except (urllib.error.URLError, ConnectionError, ssl.SSLError):
            time.sleep(0.5)
    pytest.fail(f"no answer from {url}")


def _web(tmp_path):
    web = tmp_path / "web"
    web.mkdir()
    (web / "index.html").write_text("<html>spa</html>", encoding="utf-8")
    return web


def test_staging_sites_send_no_hsts_while_prod_still_does(tmp_path):
    web = _web(tmp_path)
    suffix = uuid.uuid4().hex[:8]
    staging, prod = "a0-hsts-staging-" + suffix, "a0-hsts-prod-" + suffix
    try:
        port = _start(staging, ["-e", "STAGING_LAN_HOST=127.0.0.1", "-v", f"{STAGING_CADDYFILE}:/etc/caddy/Caddyfile:ro",
                                "-v", f"{SNIPPETS}:/etc/caddy/snippets.caddy:ro", "-v", f"{web}:/srv/memes/it/web:ro"], 443)
        insecure = ssl._create_unverified_context()  # the local CA of the throwaway container is not trusted here
        for host in ("localhost", "127.0.0.1"):
            for path in ("/", "/api/admin"):
                response = _get(f"https://{host}:{port}{path}", insecure)
                assert response.status in (200, 404), (host, path, response.status)
                assert response.headers.get("X-Frame-Options") == "DENY", "the rest of memes_site still applies"
                assert response.headers.get("Strict-Transport-Security") is None, (host, path)

        prod_port = _start(prod, ["-e", "ACME_EMAIL=ops@example.test", "-e", "METAL_HOST=http://:8081", "-e", "GENERAL_HOST=http://:8082",
                                  "-e", "IT_HOST=http://:8080", *caddy_mounts(), "-v", f"{web}:/srv/memes/it/web:ro"], 8080)
        response = _get(f"http://127.0.0.1:{prod_port}/")
        assert response.status == 200
        assert response.headers.get("Strict-Transport-Security") == "max-age=31536000"
    finally:
        subprocess.run(["docker", "rm", "-f", staging, prod], capture_output=True)
