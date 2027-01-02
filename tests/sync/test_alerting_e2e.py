"""The alerting of memes-obs from a target that is down to Telegram and the heartbeat service (#363), with containers: Alertmanager and both
Prometheus as shipped (only intervals and `for` durations shortened in copies) and a stand-in for the two services. Needs Docker."""
import json
import os
import re
import shutil
import subprocess
import time
import urllib.request
import uuid
from pathlib import Path

import pytest
import yaml

OBS = Path(__file__).resolve().parents[2] / "deploy" / "prod" / "obs"
STANDIN_IMAGE = "python:3.11-slim"

DOCKER_OK = bool(shutil.which("docker")) and subprocess.run(["docker", "info"], capture_output=True).returncode == 0
pytestmark = pytest.mark.skipif(not DOCKER_OK, reason="needs docker")

# Records what Alertmanager sends; GET /refuse makes the "Telegram" calls fail from then on.
STANDIN = '''
import json, time
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

seen, refusing = [], []

class Handler(BaseHTTPRequestHandler):
    def reply(self, code, body):
        data = json.dumps(body).encode()
        self.send_response(code)
        self.send_header("Content-Type", "application/json")
        self.send_header("Content-Length", str(len(data)))
        self.end_headers()
        self.wfile.write(data)

    def do_GET(self):
        if self.path == "/refuse":
            refusing.append(True)
        self.reply(200, seen)

    def do_POST(self):
        body = json.loads(self.rfile.read(int(self.headers["Content-Length"])) or b"{}")
        if self.path == "/heartbeat":
            seen.append({"kind": "heartbeat", "at": time.time()})
            return self.reply(200, {})
        if refusing:
            return self.reply(403, {"ok": False, "error_code": 403, "description": "Forbidden"})
        seen.append({"kind": "telegram", "path": self.path, "text": body["text"]})
        self.reply(200, {"ok": True, "result": {"message_id": 1, "date": 0, "chat": {"id": -1, "type": "group"}}})

ThreadingHTTPServer(("0.0.0.0", 8000), Handler).serve_forever()
'''


def docker(*args, check=True):
    out = subprocess.run(["docker", *args], capture_output=True, text=True, timeout=180, env={**os.environ, "MSYS_NO_PATHCONV": "1"})
    if check:
        assert out.returncode == 0, (args, out.stderr)
    return out.stdout.strip()


def shortened(source, target, *changes):
    text = source.read_text(encoding="utf-8")
    for pattern, replacement in changes:
        text, count = re.subn(pattern, replacement, text)
        assert count, (source.name, pattern)
    target.write_text(text, encoding="utf-8", newline="\n")


def prepare(folder):
    for name in ("alertmanager", "rules", "apps.d", "rules.d", "secrets"):
        (folder / name).mkdir()
    for name in ("entrypoint.sh", "telegram.tmpl"):
        shutil.copy(OBS / "alertmanager" / name, folder / "alertmanager" / name)
    shortened(OBS / "alertmanager" / "alertmanager.yml.template", folder / "alertmanager" / "alertmanager.yml.template",
              (r"group_wait: 30s", "group_wait: 1s"), (r"group_interval: [15]m", "group_interval: 2s"),
              (r"repeat_interval: 5m", "repeat_interval: 3s"))
    for name in ("shared", "memes", "apps-default"):
        shortened(OBS / "rules" / f"{name}.yml", folder / "rules" / f"{name}.yml", (r"for: \d+m", "for: 4s"))
    for name in ("prometheus.yml", "prometheus-apps.yml"):
        shortened(OBS / name, folder / name, (r"_interval: 15s", "_interval: 2s"))
    shutil.copy(OBS / "entrypoint.sh", folder / "entrypoint.sh")
    (folder / "apps.d" / "blog.yml").write_text('- targets: ["blog-web:8000"]\n  labels: {app: blog}\n', encoding="utf-8")
    for name, value in (("telegram_bot_token", "1:test"), ("telegram_chat_id", "-1"), ("heartbeat_url", "http://standin:8000/heartbeat")):
        (folder / "secrets" / name).write_text(value + "\n", encoding="utf-8")
    (folder / "standin.py").write_text(STANDIN, encoding="utf-8", newline="\n")


@pytest.fixture(scope="module")
def alerting(tmp_path_factory):
    stack = yaml.safe_load((OBS / "compose.yaml").read_text(encoding="utf-8"))["services"]
    folder = tmp_path_factory.mktemp("alerting")
    prepare(folder)
    tag = "alert-e2e-" + uuid.uuid4().hex[:8]
    names = []

    def start(alias, *args):
        name = f"{tag}-{alias}"
        names.append(name)
        docker("run", "-d", "--name", name, "--network", tag, "--network-alias", alias, *args)
        return name

    hardened = ("--read-only", "--cap-drop", "ALL", "--security-opt", "no-new-privileges:true")
    docker("network", "create", tag)
    try:
        # the stand-in also publishes on the loopback, so that the test can read what arrived
        standin = start("standin", "-p", "127.0.0.1::8000", "-v", f"{folder / 'standin.py'}:/s.py:ro", STANDIN_IMAGE, "python", "-u", "/s.py")
        am = stack["alertmanager"]
        alertmanager = start("alertmanager", *hardened, "--memory", am["mem_limit"], "--tmpfs", am["tmpfs"][0],
                             "-e", "ALERT_TELEGRAM_API_URL=http://standin:8000",
                             "-e", f"ALERT_WATCHDOG_ORIGIN={am['environment']['ALERT_WATCHDOG_ORIGIN']}",
                             "-v", f"{folder / 'alertmanager'}:/etc/obs-alertmanager:ro", "-v", f"{folder / 'secrets'}:/etc/alerting:ro",
                             "--entrypoint", am["entrypoint"][0], am["image"], *am["entrypoint"][1:], *am["command"])
        flags = (*hardened, "--tmpfs", "/prometheus:mode=1777", "--tmpfs", "/tmp", "-v", f"{folder / 'rules'}:/etc/prometheus/rules:ro")
        start("prometheus-apps", *flags, "-v", f"{folder / 'prometheus-apps.yml'}:/etc/prometheus/prometheus.yml:ro",
              "-v", f"{folder / 'apps.d'}:/etc/prometheus/apps.d:ro", "-v", f"{folder / 'rules.d'}:/etc/prometheus/rules.d:ro",
              stack["prometheus-apps"]["image"], *stack["prometheus-apps"]["command"])
        start("prometheus", *flags, "-e", "OBS_ENVS=it", "-v", f"{folder / 'prometheus.yml'}:/etc/prometheus/prometheus.yml:ro",
              "-v", f"{folder / 'entrypoint.sh'}:/etc/prometheus/entrypoint.sh:ro", "--entrypoint", "/bin/sh",
              stack["prometheus"]["image"], "/etc/prometheus/entrypoint.sh", *stack["prometheus"]["command"])
        port = docker("port", standin, "8000/tcp").splitlines()[0].rsplit(":", 1)[1]
        yield {"url": f"http://127.0.0.1:{port}", "alertmanager": alertmanager, "names": names}
    finally:
        for name in names:
            docker("rm", "-f", "-v", name, check=False)
        docker("network", "rm", tag, check=False)


def seen(alerting, path="/"):
    with urllib.request.urlopen(alerting["url"] + path, timeout=5) as reply:
        return json.load(reply)


def wait_for(alerting, what, condition, seconds=90):
    deadline, last = time.time() + seconds, None
    while time.time() < deadline:
        try:
            last = seen(alerting)
            if condition(last):
                return last
        except OSError:
            pass
        time.sleep(1)
    logs = "\n".join(f"--- {n}\n{docker('logs', '--tail', '15', n, check=False)}" for n in alerting["names"])
    pytest.fail(f"never: {what}\nseen: {last}\n{logs}")


def texts(records):
    return [r["text"] for r in records if r["kind"] == "telegram"]


def beats(records):
    return [r["at"] for r in records if r["kind"] == "heartbeat"]


def test_down_targets_of_both_prometheus_reach_telegram(alerting):
    records = wait_for(alerting, "both alerts", lambda r: any("ApplicationDown" in t for t in texts(r))
                       and any("BackendDown" in t for t in texts(r)))
    everything = "\n".join(texts(records))
    assert "FIRING [critical] blog\nApplicationDown: " in everything
    assert "FIRING [critical] memes / it\nBackendDown: " in everything
    assert all(r["path"] == "/bot1:test/sendMessage" for r in records if r["kind"] == "telegram")
    alerts = json.loads(docker("exec", alerting["alertmanager"], "amtool", "alert", "query", "-o", "json",
                               "--alertmanager.url=http://127.0.0.1:9093"))
    origins = {(a["labels"]["alertname"], a["labels"]["origin"]) for a in alerts}
    assert ("ApplicationDown", "apps") in origins and ("BackendDown", "memes") in origins


def test_the_watchdog_goes_to_the_heartbeat_only(alerting):
    records = wait_for(alerting, "three heartbeats", lambda r: len(beats(r)) >= 3)
    assert not any("Watchdog" in t for t in texts(records))


def test_the_heartbeat_stops_while_telegram_refuses(alerting):
    seen(alerting, "/refuse")
    # something new to send, so that Alertmanager finds out
    docker("exec", alerting["alertmanager"], "amtool", "alert", "add", "Probe", "severity=warning", "app=test",
           "--alertmanager.url=http://127.0.0.1:9093")
    wait_for(alerting, "no heartbeat for 12 s", lambda r: time.time() - beats(r)[-1] > 12)
