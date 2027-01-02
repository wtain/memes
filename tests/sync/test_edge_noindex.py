"""Search engines index the front page only (#342): the shared site snippet sends `X-Robots-Tag: noindex` on every path but `/`, and
`noimageindex` on `/`. The text test needs nothing; the container test proves it on the pinned Caddy image with the real prod Caddyfile
(throwaway container noindex-caddy-*, loopback port chosen by docker)."""
import os
import re
import shutil
import subprocess
import time
import urllib.error
import urllib.request
import uuid

import pytest

from tests.sync.caddy_helpers import EDGE, SNIPPETS, caddy_mounts


def _memes_site():
    text = SNIPPETS.read_text(encoding="utf-8")
    return text[text.index("(memes_site)"):]


def test_the_front_page_alone_is_indexable():
    site = _memes_site()
    matchers = dict(re.findall(r"^\t@(\w+) ((?:not )?path /)$", site, re.M))
    headers = re.findall(r"^\theader @(\w+) X-Robots-Tag (\w+)$", site, re.M)
    assert {(matchers[name], value) for name, value in headers} == {("path /", "noimageindex"), ("not path /", "noindex")}
    assert site.count("X-Robots-Tag") == 2


def _image():
    m = re.search(r"image:\s*(caddy:\S+)", (EDGE / "compose.yaml").read_text(encoding="utf-8"))
    return m.group(1) if m else None


def _docker_ok():
    return bool(shutil.which("docker")) and subprocess.run(["docker", "info"], capture_output=True).returncode == 0


def _get(url):
    try:
        with urllib.request.urlopen(url, timeout=30) as response:
            return response.status, response.headers.get_all("X-Robots-Tag")
    except urllib.error.HTTPError as error:
        return error.code, error.headers.get_all("X-Robots-Tag")


@pytest.mark.skipif(not (_image() and _docker_ok()), reason="needs docker and the pinned caddy image")
def test_the_pinned_caddy_sends_the_robots_header_by_the_requested_path(tmp_path):
    # `header` runs before try_files in Caddy's directive order, so `/` is matched before it becomes /index.html.
    web = tmp_path / "web"
    web.mkdir()
    (web / "index.html").write_text("<html>spa</html>", encoding="utf-8")
    (web / "robots.txt").write_text("User-agent: *\nAllow: /\n", encoding="utf-8")
    name = "noindex-caddy-" + uuid.uuid4().hex[:8]
    try:
        run = subprocess.run(
            ["docker", "run", "-d", "--name", name, "-p", "127.0.0.1::8080",
             "-e", "ACME_EMAIL=ops@example.test", "-e", "METAL_HOST=http://:8080", "-e", "GENERAL_HOST=http://:8081",
             "-e", "IT_HOST=http://:8082", *caddy_mounts(), "-v", f"{web}:/srv/memes/metal/web:ro", _image()],
            capture_output=True, text=True, env={**os.environ, "MSYS_NO_PATHCONV": "1"})
        if run.returncode != 0:
            pytest.skip("cannot start the pinned caddy image here: " + run.stderr[-200:])
        port = None
        for _ in range(30):
            out = subprocess.run(["docker", "port", name, "8080/tcp"], capture_output=True, text=True).stdout.strip()
            if out:
                port = out.splitlines()[0].rsplit(":", 1)[1]
                break
            time.sleep(0.3)
        assert port
        base = f"http://127.0.0.1:{port}"
        for _ in range(30):
            try:
                _get(base + "/")
                break
            except OSError:  # caddy not listening yet
                time.sleep(0.3)
        for path in ("/", "/?q=cats"):
            assert _get(base + path) == (200, ["noimageindex"]), path
        for path in ("/search", "/about", "/memes/abc", "/index.html", "/robots.txt"):
            assert _get(base + path) == (200, ["noindex"]), path
        # refused at the edge, and proxied to a backend that is not there
        for path, status in (("/api/admin", 404), ("/metrics", 404), ("/api/images", 502), ("/api/images/abc", 502)):
            assert _get(base + path) == (status, ["noindex"]), path
    finally:
        subprocess.run(["docker", "rm", "-f", name], capture_output=True)
