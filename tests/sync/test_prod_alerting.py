"""Shared alerting of the memes-obs project (#363): the Alertmanager service, its configuration, the rules and the wiring of both Prometheus.
File parsing runs everywhere; what needs amtool or promtool runs the pinned images and skips without a Docker daemon."""
import json
import os
import shutil
import subprocess
import time
import uuid
from pathlib import Path

import pytest
import yaml

PROD = Path(__file__).resolve().parents[2] / "deploy" / "prod"
OBS = PROD / "obs"
AM = OBS / "alertmanager"

DOCKER_OK = bool(shutil.which("docker")) and subprocess.run(["docker", "info"], capture_output=True).returncode == 0
needs_docker = pytest.mark.skipif(not DOCKER_OK, reason="needs docker")

TOKEN, CHAT, URL = "12345:AAbb_cc-dd", "-1001234567", "https://hb.example/ping/xyz"


@pytest.fixture(scope="module")
def stack():
    return yaml.safe_load((OBS / "compose.yaml").read_text(encoding="utf-8"))


def docker(*args):
    return subprocess.run(["docker", *args], capture_output=True, text=True, timeout=180, env={**os.environ, "MSYS_NO_PATHCONV": "1"})


def test_alertmanager_service(stack):
    svc = stack["services"]["alertmanager"]
    assert svc["image"].startswith("prom/alertmanager:v0.28.1@sha256:")
    assert (svc["mem_limit"], svc["cpus"], svc["pids_limit"]) == ("64m", 0.1, 50)
    assert svc["networks"] == ["obs"] and "ports" not in svc
    assert "--cluster.listen-address=" in svc["command"]
    assert "alertmanager_data:/alertmanager" in svc["volumes"] and "alertmanager_data" in stack["volumes"]
    assert "${ALERTING_SECRETS_DIR:-/etc/obs/alerting}:/etc/alerting:ro" in svc["volumes"]
    assert svc["environment"] == {"ALERT_TELEGRAM_API_URL": "${ALERT_TELEGRAM_API_URL:-https://api.telegram.org}",
                                  "ALERT_WATCHDOG_ORIGIN": "memes"}
    assert svc["healthcheck"]["test"] == ["CMD", "wget", "-q", "-O", "/dev/null", "http://127.0.0.1:9093/-/healthy"]


def test_routes_and_receivers():
    text = (AM / "alertmanager.yml.template").read_text(encoding="utf-8")
    cfg = yaml.safe_load(text)
    route = cfg["route"]
    assert route["receiver"] == "telegram" and route["group_by"] == ["alertname", "app", "env"] and route["repeat_interval"] == "4h"
    (watchdog,) = route["routes"]
    assert watchdog["receiver"] == "heartbeat" and watchdog["matchers"] == ['alertname="Watchdog"', 'origin="__WATCHDOG_ORIGIN__"']
    assert (watchdog["group_wait"], watchdog["group_interval"], watchdog["repeat_interval"]) == ("0s", "1m", "5m")
    receivers = {r["name"]: r for r in cfg["receivers"]}
    (telegram,) = receivers["telegram"]["telegram_configs"]
    assert telegram["send_resolved"] is True and telegram["parse_mode"] == ""
    (hook,) = receivers["heartbeat"]["webhook_configs"]
    assert hook["send_resolved"] is False


def test_the_alertmanager_files_name_no_application():
    for path in AM.iterdir():
        assert "memes" not in path.read_text(encoding="utf-8").lower(), path.name
        assert b"\r" not in path.read_bytes(), path.name


def secrets_dir(tmp_path, **override):
    folder = tmp_path / "secrets"
    folder.mkdir()
    values = {"telegram_bot_token": TOKEN, "telegram_chat_id": CHAT, "heartbeat_url": URL, **override}
    for name, value in values.items():
        if value is not None:
            (folder / name).write_bytes(value.encode())
    return folder


def render(stack, folder):
    script = ("/bin/sh /etc/obs-alertmanager/entrypoint.sh --version >/dev/null; rc=$?; [ $rc = 0 ] || exit $rc; "
              "amtool check-config /tmp/alertmanager.yml && cat /tmp/alertmanager.yml && cat /tmp/secrets/*")
    return docker("run", "--rm", "--network", "none", "--read-only", "--tmpfs", "/tmp", "-e", "ALERT_WATCHDOG_ORIGIN=main",
                  "-v", f"{AM}:/etc/obs-alertmanager:ro", "-v", f"{folder}:/etc/alerting:ro",
                  "--entrypoint", "/bin/sh", stack["services"]["alertmanager"]["image"], "-c", script)


@needs_docker
@pytest.mark.parametrize("ending", ("", "\n", "\r\n", "  \r\n"))
def test_valid_secrets_render_a_configuration_amtool_accepts(stack, tmp_path, ending):
    out = render(stack, secrets_dir(tmp_path, telegram_bot_token=TOKEN + ending, telegram_chat_id=CHAT + ending,
                                    heartbeat_url=URL + ending))
    assert out.returncode == 0, out.stdout + out.stderr
    assert f"chat_id: {CHAT}\n" in out.stdout and 'api_url: "https://api.telegram.org"' in out.stdout
    assert "\r" not in out.stdout and 'origin="main"' in out.stdout
    assert out.stdout.endswith(URL + TOKEN)     # the trimmed copies, in name order


@needs_docker
@pytest.mark.parametrize("name,value", [
    ("telegram_bot_token", None), ("telegram_bot_token", ""), ("telegram_bot_token", "not-a-token"),
    ("telegram_chat_id", None), ("telegram_chat_id", ""), ("telegram_chat_id", "@channel"), ("telegram_chat_id", "1\n2"),
    ("heartbeat_url", None), ("heartbeat_url", ""), ("heartbeat_url", "hb.example/ping"), ("heartbeat_url", "https://a b"),
])
def test_a_missing_or_malformed_secret_is_refused_by_name(stack, tmp_path, name, value):
    out = render(stack, secrets_dir(tmp_path, **{name: value}))
    assert out.returncode == 64, out.stdout + out.stderr
    assert name in out.stderr
    if value:
        assert value not in out.stdout + out.stderr


@needs_docker
def test_the_message_shows_what_the_alert_says(stack, tmp_path):
    data = {"alerts": [
        {"status": "firing", "labels": {"alertname": "BackendDown", "severity": "critical", "app": "shop", "env": "it"},
         "annotations": {"summary": "the backend <api> is down", "description": "no scrape for 5 minutes"}},
        {"status": "resolved", "labels": {"alertname": "HostDiskLow", "severity": "warning", "app": "infra"},
         "annotations": {"summary": "disk", "description": "free again"}}]}
    folder = tmp_path / "data"      # pytest makes tmp_path 0700, and the image does not run as the test's user
    folder.mkdir()
    (folder / "data.json").write_text(json.dumps(data), encoding="utf-8")
    out = docker("run", "--rm", "--network", "none", "-v", f"{AM}:/t:ro", "-v", f"{folder}:/d:ro", "--entrypoint", "amtool",
                 stack["services"]["alertmanager"]["image"], "template", "render", "--template.glob=/t/*.tmpl",
                 '--template.text={{ template "obs.telegram" . }}', "--template.data=/d/data.json")
    assert out.returncode == 0, out.stderr
    assert out.stdout.strip() == ("FIRING [critical] shop / it\nBackendDown: the backend <api> is down\nno scrape for 5 minutes\n\n"
                                  "RESOLVED [warning] infra\nHostDiskLow: disk\nfree again")


@needs_docker
def test_the_bot_token_stays_out_of_the_log(stack, tmp_path):
    folder = secrets_dir(tmp_path, telegram_bot_token="12345:VerySecretToken")
    name = "alert-log-" + uuid.uuid4().hex[:8]
    out = docker("run", "-d", "--name", name, "--network", "none", "--read-only", "--tmpfs", "/tmp",
                 "-e", "ALERT_WATCHDOG_ORIGIN=main", "-e", "ALERT_TELEGRAM_API_URL=http://127.0.0.1:1",
                 "-v", f"{AM}:/etc/obs-alertmanager:ro", "-v", f"{folder}:/etc/alerting:ro", "--entrypoint", "/bin/sh",
                 stack["services"]["alertmanager"]["image"], "/etc/obs-alertmanager/entrypoint.sh",
                 "--config.file=/tmp/alertmanager.yml", "--storage.path=/tmp/data", "--cluster.listen-address=")
    assert out.returncode == 0, out.stderr
    try:
        deadline = time.time() + 30
        while docker("exec", name, "amtool", "alert", "add", "Probe", "severity=warning", "app=test",
                     "--alertmanager.url=http://127.0.0.1:9093").returncode != 0:
            assert time.time() < deadline, docker("logs", name).stderr
            time.sleep(1)
        deadline = time.time() + 90
        while True:     # the first notification leaves after group_wait (30 s) and fails: nothing listens on port 1
            logs = docker("logs", name)
            text = logs.stdout + logs.stderr
            if "sendMessage" in text:
                break
            assert time.time() < deadline, text
            time.sleep(2)
        assert "VerySecretToken" not in text and "/bot<redacted>/sendMessage" in text, text
        stopped = time.time()
        assert docker("stop", name).returncode == 0
        assert time.time() - stopped < 8     # the signal still reaches Alertmanager
        assert docker("inspect", "-f", "{{.State.ExitCode}}", name).stdout.strip() == "0"
    finally:
        docker("rm", "-f", "-v", name)


# Stands in for Alertmanager: what it writes is what the entrypoint lets into the log.
FAKE_ALERTMANAGER = """#!/bin/sh
t=$(cat /etc/alerting/telegram_bot_token)
echo "first $t second $t"
printf 'unterminated %s' "$t"
exit 7
"""


@needs_docker
def test_the_output_is_redacted_whole_and_the_exit_status_kept(stack, tmp_path):
    folder = secrets_dir(tmp_path, telegram_bot_token="12345:VerySecretToken", heartbeat_url="https://hb.example/VerySecretPath")
    fake = tmp_path / "alertmanager"
    fake.write_bytes(FAKE_ALERTMANAGER.encode())
    fake.chmod(0o755)
    out = docker("run", "--rm", "--network", "none", "--read-only", "--tmpfs", "/tmp", "-e", "ALERT_WATCHDOG_ORIGIN=main",
                 "-v", f"{AM}:/etc/obs-alertmanager:ro", "-v", f"{folder}:/etc/alerting:ro", "-v", f"{fake}:/bin/alertmanager:ro",
                 "--entrypoint", "/bin/sh", stack["services"]["alertmanager"]["image"], "/etc/obs-alertmanager/entrypoint.sh")
    assert out.returncode == 7, out.stderr
    assert "first <redacted> second <redacted>\nunterminated <redacted>" in out.stderr
    assert "VerySecret" not in out.stdout + out.stderr


# ---------------------------------------------------------------------------------------------------------------- rules and wiring

RULES = OBS / "rules"
RULE_TESTS = Path(__file__).resolve().parent / "alert_rules"
SHIPPED = ("shared", "memes", "apps-default")


def load(path):
    return yaml.safe_load(path.read_text(encoding="utf-8"))


def rules_of(name):
    return [rule for group in load(RULES / f"{name}.yml")["groups"] for rule in group["rules"]]


@pytest.mark.parametrize("name,app", [("shared", "infra"), ("memes", "memes"), ("apps-default", None)])
def test_every_shipped_alert_is_labelled_and_described(name, app):
    for rule in rules_of(name):
        assert rule["labels"]["severity"] in ("critical", "warning"), rule["alert"]
        assert rule["labels"].get("app") == app, rule["alert"]      # apps-default takes it from the target
        assert rule["annotations"]["summary"] and rule["annotations"]["description"], rule["alert"]


@pytest.mark.parametrize("config,files,origin", [
    ("prometheus.yml", ["/etc/prometheus/rules/shared.yml", "/etc/prometheus/rules/memes.yml"], "memes"),
    ("prometheus-apps.yml", ["/etc/prometheus/rules/apps-default.yml", "/etc/prometheus/rules.d/*.yml"], "apps"),
])
def test_each_prometheus_evaluates_its_rules_and_sends_them_with_its_origin(config, files, origin):
    cfg = load(OBS / config)
    assert cfg["rule_files"] == files
    assert cfg["alerting"]["alertmanagers"] == [{"static_configs": [{"targets": ["alertmanager:9093"]}]}]
    assert cfg["alerting"]["alert_relabel_configs"] == [{"target_label": "origin", "replacement": origin}]
    assert "external_labels" not in cfg["global"]      # it would change what remote_read returns


def test_the_rule_files_are_mounted(stack):
    assert "./rules:/etc/prometheus/rules:ro" in stack["services"]["prometheus"]["volumes"]
    apps = stack["services"]["prometheus-apps"]["volumes"]
    assert "./rules/apps-default.yml:/etc/prometheus/rules/apps-default.yml:ro" in apps
    assert "${APPS_RULES_DIR:-/srv/obs/rules.d}:/etc/prometheus/rules.d:ro" in apps


def promtool(stack, *args):
    return docker("run", "--rm", "--network", "none", "-v", f"{RULES}:/rules:ro", "-v", f"{RULE_TESTS}:/tests:ro",
                  "--entrypoint", "promtool", stack["services"]["prometheus"]["image"], *args)


@needs_docker
@pytest.mark.parametrize("name", SHIPPED)
def test_promtool_checks_the_shipped_rules(stack, name):
    out = promtool(stack, "check", "rules", f"/rules/{name}.yml")
    assert out.returncode == 0, out.stdout + out.stderr


@needs_docker
@pytest.mark.parametrize("name", SHIPPED)
def test_the_rules_fire_and_stay_quiet_as_described(stack, name):
    out = promtool(stack, "test", "rules", f"/tests/{name}.test.yml")
    assert out.returncode == 0, out.stdout + out.stderr


def test_every_shipped_alert_has_a_rule_test():
    for name in SHIPPED:
        text = (RULE_TESTS / f"{name}.test.yml").read_text(encoding="utf-8")
        for rule in rules_of(name):
            assert f'alertname="{rule["alert"]}"' in text, rule["alert"]
