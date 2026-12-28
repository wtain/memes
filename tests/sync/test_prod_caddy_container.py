"""Proof, on the pinned Caddy image, that the real edge Caddyfile writes neither the searched text nor a cookie into the container log,
also when the proxy fails (the http.log.error entry of the DEFAULT logger carries request>uri and request>headers unless filtered).
Needs a docker daemon and the pinned image; skipped otherwise. Throwaway container p5d-g-caddy-*, loopback port chosen by docker."""
import os
import re
import shutil
import subprocess
import time
import urllib.error
import urllib.request
import uuid
from pathlib import Path

import pytest

from tests.sync.caddy_helpers import caddy_mounts, effective_prod_caddyfile

PROD = Path(__file__).resolve().parents[2] / "deploy" / "prod"


def _pinned_image():
    text = (PROD / "edge" / "compose.yaml").read_text(encoding="utf-8")
    m = re.search(r"image:\s*(caddy:\S+)", text)
    return m.group(1) if m else None


def _docker_ok():
    if not shutil.which("docker"):
        return False
    return subprocess.run(["docker", "info"], capture_output=True).returncode == 0


IMAGE = _pinned_image()
pytestmark = pytest.mark.skipif(not (IMAGE and _docker_ok()), reason="needs docker and the pinned caddy image")


def test_no_query_text_or_cookie_in_the_caddy_log_on_a_failed_proxy_request():
    name = "p5d-g-caddy-" + uuid.uuid4().hex[:8]
    try:
        run = subprocess.run(
            ["docker", "run", "-d", "--name", name, "-p", "127.0.0.1::8080",
             "-e", "ACME_EMAIL=ops@example.test", "-e", "METAL_HOST=http://:8080", "-e", "GENERAL_HOST=http://:8081", "-e", "IT_HOST=http://:8082",
             *caddy_mounts(), IMAGE],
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
        time.sleep(2)
        req = urllib.request.Request(f"http://127.0.0.1:{port}/api/images?q=SEARCHSECRET",
                                     headers={"Cookie": "sess=COOKIESECRET", "Authorization": "Bearer AUTHSECRET", "Referer": "http://x/?q=REFSECRET"})
        try:
            urllib.request.urlopen(req, timeout=30)
            status = 200
        except urllib.error.HTTPError as e:
            status = e.code
        assert status == 502, "the upstream alias does not resolve, the proxy must fail"
        time.sleep(1)
        log = subprocess.run(["docker", "logs", name], capture_output=True, text=True)
        text = log.stdout + log.stderr
        assert '"level":"error"' in text, "the failing request must have produced an error entry (else the test proves nothing)"
        for secret in ("SEARCHSECRET", "COOKIESECRET", "AUTHSECRET", "REFSECRET"):
            assert secret not in text
    finally:
        subprocess.run(["docker", "rm", "-f", name], capture_output=True)


# ------------------------------------------------------------------------------------------------------------------ O6b: metrics and file log

def _caddyfile():
    return effective_prod_caddyfile()


def _deleted_fields(text):
    """The set of fields each `format filter { ... fields { ... } }` block of `text` deletes, one set per block, in order."""
    out = []
    for block in re.findall(r"format filter \{.*?fields \{(.*?)\}\s*\}", text, re.S):
        lines = [line.strip() for line in block.splitlines() if line.strip() and not line.strip().startswith("#")]
        assert all(line.endswith(" delete") for line in lines), lines  # only deletions: no field is kept or rewritten
        out.append({line[:-len(" delete")] for line in lines})
    return out


REQUIRED_DELETIONS = {"request>uri", "request>headers", "request>tls", "request>remote_ip", "request>remote_port", "request>client_ip",
                      "resp_headers"}


def test_file_log_carries_the_same_filter_as_the_stdout_log_and_is_bounded():
    # Pure file parsing, runs without docker (the container test below proves it for real).
    text = _caddyfile()
    snippet = text[text.index("(quiet_log)"):text.index("(memes_site)")]
    file_part = snippet[snippet.index("log access_file"):]
    assert "output file /var/log/caddy/access.log" in file_part
    assert "roll_size 10MiB" in file_part and "roll_keep 5" in file_part
    # Three filters, parsed one by one: the default (error) logger of the global block, the snippet's stdout log and its file log.
    # Each deletes the same set, which holds every required field.
    assert len(_deleted_fields(text[:text.index("(quiet_log)")])) == 1
    assert len(_deleted_fields(snippet[snippet.index("output stderr"):snippet.index("log access_file")])) == 1
    assert len(_deleted_fields(file_part)) == 1
    sets = _deleted_fields(text)
    assert len(sets) == 3
    for deleted in sets:
        assert REQUIRED_DELETIONS <= deleted, REQUIRED_DELETIONS - deleted
        assert deleted == sets[0]
    # the id is read from the RESPONSE (server generated), never from the request
    assert "log_append request_id {http.response.header.X-Request-ID}" in snippet
    assert "http.request.header" not in snippet


def test_metrics_listener_is_internal_and_public_sites_refuse_metrics():
    text = _caddyfile()
    assert re.search(r"^http://:9180 \{\s*@outside not remote_ip 172\.30\.0\.0/24 127\.0\.0\.1/32\s*respond @outside 404\s*metrics\s*\}", text, re.M)
    global_block = text[:text.index("(quiet_log)")]
    assert re.search(r"^\tmetrics$", global_block, re.M)  # the global option (spec 5.4), not the per-server one
    assert not re.search(r"^\tservers \{[^}]*\bmetrics\b", global_block, re.M)
    assert "/metrics*" in re.search(r"@unmounted path ([^\n]*)", text).group(1)
    compose = (PROD / "edge" / "compose.yaml").read_text(encoding="utf-8")
    assert "9180" not in compose and "9181" not in compose and "2019" not in compose  # never published, admin API not exposed
    assert "/var/log/caddy" in compose


def _wait_port(name):
    for _ in range(30):
        out = subprocess.run(["docker", "port", name, "8080/tcp"], capture_output=True, text=True).stdout.strip()
        if out:
            return out.splitlines()[0].rsplit(":", 1)[1]
        time.sleep(0.3)
    return None


@pytest.mark.skipif(not (IMAGE and _docker_ok()), reason="needs docker and the pinned caddy image")
def test_metrics_internal_only_and_file_log_holds_no_query_cookie_or_authorization():
    name = "o6b-caddy-" + uuid.uuid4().hex[:8]
    try:
        run = subprocess.run(
            ["docker", "run", "-d", "--name", name, "-p", "127.0.0.1::8080",
             "-e", "ACME_EMAIL=ops@example.test", "-e", "METAL_HOST=http://:8080", "-e", "GENERAL_HOST=http://:8081", "-e", "IT_HOST=http://:8082",
             *caddy_mounts(), IMAGE],
            capture_output=True, text=True, env={**os.environ, "MSYS_NO_PATHCONV": "1"})
        if run.returncode != 0:
            pytest.skip("cannot start the pinned caddy image here: " + run.stderr[-200:])
        port = _wait_port(name)
        assert port
        time.sleep(2)

        # the metrics listener answers inside the container (the edge network's view) ...
        inner = subprocess.run(["docker", "exec", name, "wget", "-qO-", "http://127.0.0.1:9180/metrics"], capture_output=True, text=True)
        assert inner.returncode == 0 and ("caddy_http_" in inner.stdout or "go_goroutines" in inner.stdout)
        # ... and is not published, and the public site refuses the path
        assert "9180" not in subprocess.run(["docker", "port", name], capture_output=True, text=True).stdout
        for path in ("/metrics", "/metrics?q=SEARCHSECRET"):
            req = urllib.request.Request(f"http://127.0.0.1:{port}{path}",
                                         headers={"Cookie": "sess=COOKIESECRET", "Authorization": "Bearer AUTHSECRET"})
            with pytest.raises(urllib.error.HTTPError) as err:
                urllib.request.urlopen(req, timeout=30)
            assert err.value.code == 404
        # a proxied request (502: the upstream alias does not resolve) with a client-sent id
        req = urllib.request.Request(f"http://127.0.0.1:{port}/api/images?q=SEARCHSECRET",
                                     headers={"Cookie": "sess=COOKIESECRET", "Authorization": "Bearer AUTHSECRET",
                                              "X-Request-ID": "CLIENTIDSECRET", "Referer": "http://x/?q=REFSECRET"})
        with pytest.raises(urllib.error.HTTPError):
            urllib.request.urlopen(req, timeout=30)
        time.sleep(1)
        log = subprocess.run(["docker", "exec", name, "cat", "/var/log/caddy/access.log"], capture_output=True, text=True).stdout
        assert '"path":"/api/images"' in log and '"path":"/metrics"' in log, "the file log must hold the requests (else the test proves nothing)"
        container_log = subprocess.run(["docker", "logs", name], capture_output=True, text=True)
        for text in (log, container_log.stdout + container_log.stderr):
            for secret in ("SEARCHSECRET", "COOKIESECRET", "AUTHSECRET", "REFSECRET", "CLIENTIDSECRET", "Cookie", "Authorization"):
                assert secret not in text
            for field in ("remote_ip", "remote_port", "client_ip", "resp_headers"):
                assert field not in text
    finally:
        subprocess.run(["docker", "rm", "-f", name], capture_output=True)


@pytest.mark.skipif(not (IMAGE and _docker_ok()), reason="needs docker and the pinned caddy image")
def test_response_headers_such_as_content_disposition_never_reach_the_logs():
    # A real upstream (`caddy respond` on the same image, alias api-metal on a throwaway network) answers like GET /api/images/<id>:
    # a Content-Disposition with a file name and the server-generated X-Request-ID. The response passes through the edge Caddy,
    # so the absence of the header in its logs is not vacuous.
    suffix = uuid.uuid4().hex[:8]
    network, upstream, edge = "o6b-net-" + suffix, "o6b-up-" + suffix, "o6b-edge-" + suffix
    env = {**os.environ, "MSYS_NO_PATHCONV": "1"}
    try:
        if subprocess.run(["docker", "network", "create", network], capture_output=True).returncode != 0:
            pytest.skip("cannot create a docker network here")
        up = subprocess.run(
            ["docker", "run", "-d", "--name", upstream, "--network", network, "--network-alias", "api-metal", IMAGE,
             "caddy", "respond", "--listen", ":8000", "--status", "200",
             "--header", "Content-Disposition: inline; filename=UPLOADNAMESECRET.jpg",  # the flag is CSV-parsed: no quotes
             "--header", "X-Request-ID: 0123456789abcdef0123456789abcdef", "image-bytes"],
            capture_output=True, text=True, env=env)
        if up.returncode != 0:
            pytest.skip("cannot start the upstream container here: " + up.stderr[-200:])
        run = subprocess.run(
            ["docker", "run", "-d", "--name", edge, "--network", network, "-p", "127.0.0.1::8080",
             "-e", "ACME_EMAIL=ops@example.test", "-e", "METAL_HOST=http://:8080", "-e", "GENERAL_HOST=http://:8081", "-e", "IT_HOST=http://:8082",
             *caddy_mounts(), IMAGE],
            capture_output=True, text=True, env=env)
        if run.returncode != 0:
            pytest.skip("cannot start the pinned caddy image here: " + run.stderr[-200:])
        port = _wait_port(edge)
        assert port
        response = None
        for _ in range(20):  # the upstream may still be starting
            try:
                response = urllib.request.urlopen(f"http://127.0.0.1:{port}/api/images/abc?q=SEARCHSECRET", timeout=30)
                break
            except OSError:  # HTTPError (upstream still starting) and connection reset/refused (caddy not listening yet) are both URLError/OSError
                time.sleep(0.5)
        assert response is not None and response.status == 200
        assert "UPLOADNAMESECRET" in response.headers.get("Content-Disposition", ""), "the header must pass through (else this proves nothing)"
        time.sleep(1)
        file_log = subprocess.run(["docker", "exec", edge, "cat", "/var/log/caddy/access.log"], capture_output=True, text=True).stdout
        container = subprocess.run(["docker", "logs", edge], capture_output=True, text=True)
        assert '"path":"/api/images/abc"' in file_log and '"status":200' in file_log
        assert '"request_id":"0123456789abcdef0123456789abcdef"' in file_log  # appended from the response placeholder: survives
        for text in (file_log, container.stdout + container.stderr):
            for needle in ("UPLOADNAMESECRET", "Content-Disposition", "resp_headers", "SEARCHSECRET"):
                assert needle not in text
    finally:
        subprocess.run(["docker", "rm", "-f", edge, upstream], capture_output=True)
        subprocess.run(["docker", "network", "rm", network], capture_output=True)


def test_auth_routes_pass_to_the_backend_and_the_callbacks_code_and_state_never_reach_the_logs():
    # Auth A1: /api/auth/* is not refused at the edge (it is no @unmounted prefix), and the Google callback's query string (an
    # authorization code and the state) and the flow and session cookies stay out of both Caddy logs. A real upstream (`caddy respond`,
    # alias api-metal) answers with a marker header and a Set-Cookie, so the pass-through and the absence in the logs are not vacuous.
    suffix = uuid.uuid4().hex[:8]
    network, upstream, edge = "a1-net-" + suffix, "a1-up-" + suffix, "a1-edge-" + suffix
    env = {**os.environ, "MSYS_NO_PATHCONV": "1"}
    try:
        if subprocess.run(["docker", "network", "create", network], capture_output=True).returncode != 0:
            pytest.skip("cannot create a docker network here")
        up = subprocess.run(
            ["docker", "run", "-d", "--name", upstream, "--network", network, "--network-alias", "api-metal", IMAGE,
             "caddy", "respond", "--listen", ":8000", "--status", "200",
             "--header", "X-Upstream: backend",
             "--header", "Set-Cookie: __Host-memes_session=SESSIONSECRET; Path=/; Secure; HttpOnly; SameSite=Lax", "ok"],
            capture_output=True, text=True, env=env)
        if up.returncode != 0:
            pytest.skip("cannot start the upstream container here: " + up.stderr[-200:])
        run = subprocess.run(
            ["docker", "run", "-d", "--name", edge, "--network", network, "-p", "127.0.0.1::8080",
             "-e", "ACME_EMAIL=ops@example.test", "-e", "METAL_HOST=http://:8080", "-e", "GENERAL_HOST=http://:8081", "-e", "IT_HOST=http://:8082",
             *caddy_mounts(), IMAGE],
            capture_output=True, text=True, env=env)
        if run.returncode != 0:
            pytest.skip("cannot start the pinned caddy image here: " + run.stderr[-200:])
        port = _wait_port(edge)
        assert port
        base = f"http://127.0.0.1:{port}"
        callback = None
        for _ in range(20):  # the upstream may still be starting
            try:
                callback = urllib.request.urlopen(urllib.request.Request(
                    base + "/api/auth/callback/google?code=SECRETCODE&state=SECRETSTATE",
                    headers={"Cookie": "__Host-memes_oauth=SECRETFLOW"}), timeout=30)
                break
            except OSError:
                time.sleep(0.5)
        assert callback is not None and callback.status == 200 and callback.headers.get("X-Upstream") == "backend"
        others = [
            urllib.request.Request(base + "/api/auth/login/google?next=/memes/SECRETNEXT"),
            urllib.request.Request(base + "/api/auth/token/google", data=b'{"idToken":"SECRETIDTOKEN"}', method="POST",
                                   headers={"Content-Type": "application/json"}),
            urllib.request.Request(base + "/api/auth/logout", data=b"", method="POST",
                                   headers={"Authorization": "Bearer SECRETBEARER", "Origin": "https://metal.example"}),
            urllib.request.Request(base + "/api/auth/me", headers={"Cookie": "__Host-memes_session=SECRETCOOKIE"}),
        ]
        for req in others:
            with urllib.request.urlopen(req, timeout=30) as response:
                assert response.status == 200 and response.headers.get("X-Upstream") == "backend", req.full_url
        time.sleep(1)
        file_log = subprocess.run(["docker", "exec", edge, "cat", "/var/log/caddy/access.log"], capture_output=True, text=True).stdout
        container = subprocess.run(["docker", "logs", edge], capture_output=True, text=True)
        assert '"path":"/api/auth/callback/google"' in file_log, "the file log must hold the request (else the test proves nothing)"
        for text in (file_log, container.stdout + container.stderr):
            assert "SECRET" not in text
            assert "memes_oauth" not in text and "memes_session" not in text
    finally:
        subprocess.run(["docker", "rm", "-f", edge, upstream], capture_output=True)
        subprocess.run(["docker", "network", "rm", network], capture_output=True)


def test_people_routes_pass_to_the_backend_and_neither_the_request_uri_nor_authorization_reach_the_logs():
    # Auth A2: /api/people/* is not refused at the edge (it is no @unmounted prefix; GET and POST pass), and the query string, the
    # Authorization header and the session cookie stay out of both Caddy logs; the path (with user and invite ids) is logged by
    # design, see the known accepted exception in docs/observability.md. A real upstream (`caddy respond`, alias
    # api-metal) answers with a marker header, so the pass-through and the absence in the logs are not vacuous.
    suffix = uuid.uuid4().hex[:8]
    network, upstream, edge = "a2-net-" + suffix, "a2-up-" + suffix, "a2-edge-" + suffix
    env = {**os.environ, "MSYS_NO_PATHCONV": "1"}
    try:
        if subprocess.run(["docker", "network", "create", network], capture_output=True).returncode != 0:
            pytest.skip("cannot create a docker network here")
        up = subprocess.run(
            ["docker", "run", "-d", "--name", upstream, "--network", network, "--network-alias", "api-metal", IMAGE,
             "caddy", "respond", "--listen", ":8000", "--status", "200", "--header", "X-Upstream: backend", "[]"],
            capture_output=True, text=True, env=env)
        if up.returncode != 0:
            pytest.skip("cannot start the upstream container here: " + up.stderr[-200:])
        run = subprocess.run(
            ["docker", "run", "-d", "--name", edge, "--network", network, "-p", "127.0.0.1::8080",
             "-e", "ACME_EMAIL=ops@example.test", "-e", "METAL_HOST=http://:8080", "-e", "GENERAL_HOST=http://:8081", "-e", "IT_HOST=http://:8082",
             *caddy_mounts(), IMAGE],
            capture_output=True, text=True, env=env)
        if run.returncode != 0:
            pytest.skip("cannot start the pinned caddy image here: " + run.stderr[-200:])
        port = _wait_port(edge)
        assert port
        base = f"http://127.0.0.1:{port}"
        headers = {"Authorization": "Bearer SECRETBEARER", "Cookie": "__Host-memes_session=SECRETCOOKIE"}
        users = None
        for _ in range(20):  # the upstream may still be starting
            try:
                users = urllib.request.urlopen(urllib.request.Request(base + "/api/people/users", headers=headers), timeout=30)
                break
            except OSError:
                time.sleep(0.5)
        assert users is not None and users.status == 200 and users.headers.get("X-Upstream") == "backend"
        others = [
            urllib.request.Request(base + "/api/people/invites", headers=headers),
            urllib.request.Request(base + "/api/people/invites", data=b'{"email":"SECRETMAIL@example.test","role":"user"}', method="POST",
                                   headers={**headers, "Content-Type": "application/json"}),
            urllib.request.Request(base + "/api/people/users/00000000-0000-0000-0000-000000000000/disable?q=SECRETQUERY", data=b"", method="POST", headers=headers),
        ]
        for req in others:
            with urllib.request.urlopen(req, timeout=30) as response:
                assert response.status == 200 and response.headers.get("X-Upstream") == "backend", req.full_url
        time.sleep(1)
        file_log = subprocess.run(["docker", "exec", edge, "cat", "/var/log/caddy/access.log"], capture_output=True, text=True).stdout
        container = subprocess.run(["docker", "logs", edge], capture_output=True, text=True)
        assert '"path":"/api/people/users"' in file_log, "the file log must hold the request (else the test proves nothing)"
        for text in (file_log, container.stdout + container.stderr):
            assert "SECRET" not in text
            assert "Authorization" not in text and "memes_session" not in text
    finally:
        subprocess.run(["docker", "rm", "-f", edge, upstream], capture_output=True)
        subprocess.run(["docker", "network", "rm", network], capture_output=True)


def test_contribution_routes_pass_to_the_backend_and_no_text_query_or_credential_reaches_the_logs():
    # Auth A4: /api/contributions/* is not refused at the edge (it is no @unmounted prefix; GET and POST pass), while PUT, PATCH and
    # DELETE under it answer 404 at the edge (the @writes rule; every contribution write is a POST). The note text, the comment, the
    # query string, the Authorization header and the session cookie stay out of both Caddy logs; the path (with a contribution id or
    # an image id) is logged by design, see the known accepted exception in docs/observability.md.
    suffix = uuid.uuid4().hex[:8]
    network, upstream, edge = "a4-net-" + suffix, "a4-up-" + suffix, "a4-edge-" + suffix
    env = {**os.environ, "MSYS_NO_PATHCONV": "1"}
    try:
        if subprocess.run(["docker", "network", "create", network], capture_output=True).returncode != 0:
            pytest.skip("cannot create a docker network here")
        up = subprocess.run(
            ["docker", "run", "-d", "--name", upstream, "--network", network, "--network-alias", "api-metal", IMAGE,
             "caddy", "respond", "--listen", ":8000", "--status", "200", "--header", "X-Upstream: backend", "[]"],
            capture_output=True, text=True, env=env)
        if up.returncode != 0:
            pytest.skip("cannot start the upstream container here: " + up.stderr[-200:])
        run = subprocess.run(
            ["docker", "run", "-d", "--name", edge, "--network", network, "-p", "127.0.0.1::8080",
             "-e", "ACME_EMAIL=ops@example.test", "-e", "METAL_HOST=http://:8080", "-e", "GENERAL_HOST=http://:8081", "-e", "IT_HOST=http://:8082",
             *caddy_mounts(), IMAGE],
            capture_output=True, text=True, env=env)
        if run.returncode != 0:
            pytest.skip("cannot start the pinned caddy image here: " + run.stderr[-200:])
        port = _wait_port(edge)
        assert port
        base = f"http://127.0.0.1:{port}"
        headers = {"Authorization": "Bearer SECRETBEARER", "Cookie": "__Host-memes_session=SECRETCOOKIE"}
        mine = None
        for _ in range(20):  # the upstream may still be starting
            try:
                mine = urllib.request.urlopen(urllib.request.Request(base + "/api/contributions/mine?q=SECRETQUERY", headers=headers), timeout=30)
                break
            except OSError:
                time.sleep(0.5)
        assert mine is not None and mine.status == 200 and mine.headers.get("X-Upstream") == "backend"
        zero = "00000000-0000-0000-0000-000000000000"
        json_headers = {**headers, "Content-Type": "application/json"}
        passed = [
            urllib.request.Request(base + "/api/contributions/notes", data=b'{"imageId":"' + zero.encode() + b'","text":"SECRETNOTE"}',
                                   method="POST", headers=json_headers),
            urllib.request.Request(base + "/api/contributions/flags", data=b'{"imageId":"' + zero.encode() + b'","reason":"other","comment":"SECRETCOMMENT"}',
                                   method="POST", headers=json_headers),
            urllib.request.Request(base + f"/api/contributions/{zero}/withdraw?q=SECRETQUERY", data=b"", method="POST", headers=headers),
            urllib.request.Request(base + f"/api/contributions/context/{zero}", headers=headers),
        ]
        for req in passed:
            with urllib.request.urlopen(req, timeout=30) as response:
                assert response.status == 200 and response.headers.get("X-Upstream") == "backend", req.full_url
        for method in ("PUT", "PATCH", "DELETE"):
            refused = urllib.request.Request(base + f"/api/contributions/{zero}", data=b'{"text":"SECRETNOTE"}', method=method, headers=json_headers)
            with pytest.raises(urllib.error.HTTPError) as info:
                urllib.request.urlopen(refused, timeout=30)
            assert info.value.code == 404 and info.value.headers.get("X-Upstream") is None, method
        time.sleep(1)
        file_log = subprocess.run(["docker", "exec", edge, "cat", "/var/log/caddy/access.log"], capture_output=True, text=True).stdout
        container = subprocess.run(["docker", "logs", edge], capture_output=True, text=True)
        assert '"path":"/api/contributions/mine"' in file_log, "the file log must hold the request (else the test proves nothing)"
        for text in (file_log, container.stdout + container.stderr):
            assert "SECRET" not in text
            assert "Authorization" not in text and "memes_session" not in text
    finally:
        subprocess.run(["docker", "rm", "-f", edge, upstream], capture_output=True)
        subprocess.run(["docker", "network", "rm", network], capture_output=True)


UPSTREAM_READER_IMAGE = "python:3.11-slim"
UPSTREAM_READER = r"""
import http.server
class H(http.server.BaseHTTPRequestHandler):
    def do_POST(self):
        left = int(self.headers.get("Content-Length") or 0)
        while left > 0:
            chunk = self.rfile.read(min(left, 1 << 20))
            if not chunk:
                break
            left -= len(chunk)
        self.send_response(200 if left == 0 else 400)
        self.send_header("X-Upstream", "backend")
        self.send_header("Content-Length", "0")
        self.end_headers()
    def log_message(self, *args):
        pass
http.server.ThreadingHTTPServer(("", 8000), H).serve_forever()
"""


def test_contributor_uploads_pass_with_45mb_while_the_dev_upload_route_stays_refused():
    # Auth A6 (plan D7): POST /api/contributions/uploads has its own 45MiB body bound at the edge (the generic /api/* bound is 64KB, which
    # still applies to the other contribution routes); POST /api/uploads stays an @unmounted prefix (404 at the edge).
    suffix = uuid.uuid4().hex[:8]
    network, upstream, edge = "a6-net-" + suffix, "a6-up-" + suffix, "a6-edge-" + suffix
    env = {**os.environ, "MSYS_NO_PATHCONV": "1"}
    try:
        if subprocess.run(["docker", "network", "create", network], capture_output=True).returncode != 0:
            pytest.skip("cannot create a docker network here")
        # The body bound only bites while the body is read, so the upstream must read it all (`caddy respond` does not): a stdlib
        # server in the python image the backend is built from, used only if it is already present (never pulled here).
        if subprocess.run(["docker", "image", "inspect", UPSTREAM_READER_IMAGE], capture_output=True).returncode != 0:
            pytest.skip(f"needs the local image {UPSTREAM_READER_IMAGE}")
        up = subprocess.run(
            ["docker", "run", "-d", "--name", upstream, "--network", network, "--network-alias", "api-metal", UPSTREAM_READER_IMAGE,
             "python", "-c", UPSTREAM_READER],
            capture_output=True, text=True, env=env)
        if up.returncode != 0:
            pytest.skip("cannot start the upstream container here: " + up.stderr[-200:])
        run = subprocess.run(
            ["docker", "run", "-d", "--name", edge, "--network", network, "-p", "127.0.0.1::8080",
             "-e", "ACME_EMAIL=ops@example.test", "-e", "METAL_HOST=http://:8080", "-e", "GENERAL_HOST=http://:8081", "-e", "IT_HOST=http://:8082",
             *caddy_mounts(), IMAGE],
            capture_output=True, text=True, env=env)
        if run.returncode != 0:
            pytest.skip("cannot start the pinned caddy image here: " + run.stderr[-200:])
        port = _wait_port(edge)
        assert port
        base = f"http://127.0.0.1:{port}"
        headers = {"Content-Type": "multipart/form-data; boundary=zz"}

        def post(path, size):
            req = urllib.request.Request(base + path, data=b"x" * size, method="POST", headers=headers)
            try:
                with urllib.request.urlopen(req, timeout=60) as response:
                    return response.status, response.headers.get("X-Upstream")
            except urllib.error.HTTPError as error:
                return error.code, error.headers.get("X-Upstream")

        for _ in range(20):  # the upstream may still be starting
            try:
                if post("/api/contributions/uploads", 10)[0] == 200:
                    break
            except OSError:
                pass
            time.sleep(0.5)
        # The edge bound is 45MiB (47,185,920 bytes), exactly the backend's contributions.upload_max_body_mb x 1024 x 1024, so a body
        # between the SI 45 MB (45,000,000) and 45 MiB reaches the backend (whose own 413 carries {"detail": "too_large"}).
        assert post("/api/contributions/uploads", 45 * 1000 * 1000 + 1) == (200, "backend")
        assert post("/api/contributions/uploads", 45 * 1024 * 1024) == (200, "backend")
        assert post("/api/contributions/uploads", 45 * 1024 * 1024 + 1)[0] == 413
        assert post("/api/contributions/notes", 100 * 1024)[0] == 413          # the generic 64KB bound still applies there
        assert post("/api/contributions/uploads/x", 100 * 1024)[0] == 413     # exact path only
        for path in ("/api/uploads", "/api/uploads/x"):
            assert post(path, 10) == (404, None), path
    finally:
        subprocess.run(["docker", "rm", "-f", edge, upstream], capture_output=True)
        subprocess.run(["docker", "network", "rm", network], capture_output=True)


# ------------------------------------------------------------------------------------------------- site files of other applications

_HOSTS = ["-e", "ACME_EMAIL=ops@example.test", "-e", "METAL_HOST=http://:8080", "-e", "GENERAL_HOST=http://:8081", "-e", "IT_HOST=http://:8082"]


@pytest.mark.skipif(not (IMAGE and _docker_ok()), reason="needs docker and the pinned caddy image")
def test_an_empty_sites_folder_is_a_valid_configuration(tmp_path):
    run = subprocess.run(["docker", "run", "--rm", *_HOSTS, *caddy_mounts(tmp_path), IMAGE,
                          "caddy", "validate", "--config", "/etc/caddy/Caddyfile", "--adapter", "caddyfile"],
                         capture_output=True, text=True, env={**os.environ, "MSYS_NO_PATHCONV": "1"})
    assert run.returncode == 0, run.stderr[-2000:]


@pytest.mark.skipif(not (IMAGE and _docker_ok()), reason="needs docker and the pinned caddy image")
def test_a_site_file_of_another_app_is_served(tmp_path):
    (tmp_path / "other.caddy").write_text('http://:8090 {\n\trespond "hello-from-app"\n}\n', encoding="utf-8")
    name = "edge-sites-" + uuid.uuid4().hex[:8]
    try:
        run = subprocess.run(["docker", "run", "-d", "--name", name, "-p", "127.0.0.1::8090", *_HOSTS, *caddy_mounts(tmp_path), IMAGE],
                             capture_output=True, text=True, env={**os.environ, "MSYS_NO_PATHCONV": "1"})
        if run.returncode != 0:
            pytest.skip("cannot start the pinned caddy image here: " + run.stderr[-200:])
        port = None
        for _ in range(30):
            out = subprocess.run(["docker", "port", name, "8090/tcp"], capture_output=True, text=True).stdout.strip()
            if out:
                port = out.splitlines()[0].rsplit(":", 1)[1]
                break
            time.sleep(0.3)
        assert port
        time.sleep(2)
        with urllib.request.urlopen(f"http://127.0.0.1:{port}/", timeout=30) as response:
            assert response.read() == b"hello-from-app"
    finally:
        subprocess.run(["docker", "rm", "-f", name], capture_output=True)
