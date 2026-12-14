"""Auth A6 Task 3: `sync.pull` end to end with the contribution-inbox step, against the two-schema fixture (ocrdb_test via `sync_pair`) and the
real gate on a temporary tree (LocalTransport, as the bug-report tests use it). Every file path is under tmp_path; PATH_INGESTION_SOURCE and
BASE_PATH point at empty temp directories that must stay empty."""
import hashlib
import io
import json
import os
import uuid

import pytest

from sync import connect
from sync.config import SyncSettings
from sync.files.transport import LocalTransport
from sync.pull import cli, state
from tests.integration.sync.test_pull import ANSWER, NOW, rid, seed_prod, world  # noqa: F401  (world is a fixture)
from tests.sync.gate_helpers import ENV_NAME, Tree

SENTINEL = b"SENTINEL-UPLOAD-BODY-e2e-77ad"


def sha(data: bytes) -> str:
    return hashlib.sha256(data).hexdigest()


def inbox_name(i: int) -> str:
    return f"{uuid.UUID(int=(i + 1) << 96)}.png"


@pytest.fixture()
def live(tmp_path, monkeypatch):
    root = tmp_path / "live"
    (root / "inbox").mkdir(parents=True)
    (root / "images").mkdir()
    monkeypatch.setenv("PATH_INGESTION_SOURCE", str(root / "inbox"))
    monkeypatch.setenv("BASE_PATH", str(root / "images"))
    yield root
    assert list((root / "inbox").iterdir()) == [] and list((root / "images").iterdir()) == []


@pytest.fixture()
def gate(tmp_path):
    (tmp_path / "prod").mkdir()
    tree = Tree(tmp_path / "prod", free_floor_pct="0")

    def put(name, data):
        p = tree.inbox / name
        p.write_bytes(data)
        old = p.stat().st_mtime - 3600
        os.utime(p, (old, old))

    tree.put_inbox = put
    return tree


@pytest.fixture()
def command(world, tmp_path, monkeypatch, live, gate):  # noqa: F811
    monkeypatch.setattr(connect, "handshake", lambda *a, capabilities=None, **k: [{"step": "H1", "ok": True, "detail": "ok"}])

    class Opener:
        def __init__(self, env, tool, mode="normal", settings=None):
            pass

        def __enter__(self):
            world.prod.query("SET default_transaction_read_only = on")
            return {"dev": world.dev, "prod": world.prod, "prod_reader_conn": None}

        def __exit__(self, *exc):
            return None

    settings = SyncSettings("general", {"state_dir": str(tmp_path / "state"), "dev": {"database": "ocrdb_test"},
                                        "prod": {"database": "ocrdb_test", "reader_role": "memes_general_sync_r", "api_url": "https://x.test"},
                                        "pull": {"bug_reports": {"dev_dir": str(tmp_path / "dev-bug")},
                                                 "contribution_inbox": {"dev_dir": str(tmp_path / "dev-inbox")}}}, root=tmp_path)

    def run(*argv, run_id, transport=None):
        out, err = io.StringIO(), io.StringIO()
        t = transport or LocalTransport(ENV_NAME, gate.conf_path, gate.incoming)
        args = cli.build_parser().parse_args(["--env", "general", *argv, "--run-id", run_id])
        code = cli.run_pull(args, settings=settings, session_opener=Opener, transport=t,
                            capabilities=lambda url: {"stage": "prod", "environment": "general", "features": {"ratings": False}},
                            now=NOW, out=out, err=err, ask=lambda prompt: ANSWER)
        return code, out.getvalue(), err.getvalue(), tmp_path / "state" / "runs" / run_id, t

    return run


def report_of(folder):
    return json.loads((folder / "report.json").read_text())


def state_of(tmp_path):
    return json.loads((tmp_path / "state" / state.STATE_FILE).read_text())


def test_a_pull_brings_the_uploads_into_the_dev_inbox_and_acknowledges_them(world, command, gate, tmp_path):  # noqa: F811
    seed_prod(world)
    files = {inbox_name(i): SENTINEL + b"%d" % i for i in range(2)}
    for n, d in files.items():
        gate.put_inbox(n, d)
    code, out, err, folder, t = command(run_id=rid(1))
    assert code == 0, (out, err)
    doc = report_of(folder)
    sec = doc["sections"][0]
    assert sec["flags"]["contribution_inbox"] == "on"
    ids = sorted(n.split(".")[0] for n in files)
    assert sec["lists"]["contribution_inbox_to_fetch"]["ids"] == ids
    assert not (tmp_path / "dev-inbox").exists() and sorted(p.name for p in gate.inbox.iterdir()) == sorted(files)  # a dry run
    blob = (folder / "report.json").read_text() + (folder / "report.md").read_text() + out
    for needle in [SENTINEL.decode(), ".png", "contrib-"] + [sha(d) for d in files.values()]:
        assert needle not in blob

    code, out, err, folder, t = command("--apply", "--yes", "--plan-hash", doc["plan_hash"], run_id=rid(2))
    assert code == 0, (out, err)
    dev = {p.name: p.read_bytes() for p in (tmp_path / "dev-inbox").iterdir() if p.is_file()}
    assert dev == {f"contrib-{n[:8]}-{sha(d)[:12]}.png": d for n, d in files.items()}
    assert list(gate.inbox.iterdir()) == []
    st = state_of(tmp_path)
    assert list(st)[-2:] == ["bug_reports", "contribution_inbox"]
    assert st["contribution_inbox"] == {"status": "done", "pulled": 2, "deleted_on_prod": 2, "failed": 0}
    # the apply re-plans (one listing for the report), then the step lists again, fetches and acknowledges
    assert [c for c in t.calls if c.endswith(" inbox")] == ["pull-list inbox", "pull-list inbox", "pull-tar inbox", "delete-verified inbox"]


def test_skip_files_skips_the_inbox_step_and_changes_the_plan_hash(world, command, gate, tmp_path):  # noqa: F811
    seed_prod(world)
    gate.put_inbox(inbox_name(0), SENTINEL)
    code, out, err, folder, t = command("--skip-files", run_id=rid(1))
    assert code == 0, (out, err)
    sec = report_of(folder)["sections"][0]
    assert sec["flags"]["contribution_inbox"] == "off" and "contribution_inbox_to_fetch" not in sec.get("lists", {})
    code, *_ = command("--skip-files", "--apply", "--yes", "--plan-hash", report_of(folder)["plan_hash"], run_id=rid(2))
    assert code == 0
    assert state_of(tmp_path)["contribution_inbox"]["status"] == "skipped" and len(list(gate.inbox.iterdir())) == 1
    assert not [c for c in t.calls if c.endswith(" inbox")]


def test_an_old_gate_skips_the_step_with_an_attention_check_and_the_pull_still_succeeds(world, command, gate, tmp_path):  # noqa: F811
    seed_prod(world)
    gate.put_inbox(inbox_name(0), SENTINEL)

    class OldGate(LocalTransport):
        def handshake(self):
            data = super().handshake()
            return dict(data, version="1")

    old = OldGate(ENV_NAME, gate.conf_path, gate.incoming)
    code, out, err, folder, _ = command(run_id=rid(1), transport=old)
    assert code == 0, (out, err)
    doc = report_of(folder)
    sec = doc["sections"][0]
    assert sec["flags"]["contribution_inbox"] == "off"
    assert {"id": "contribution_inbox_gate_old", "status": "attention", "severity": "info", "detail": "gate_version_below_2"} in sec["checks"]
    code, out, err, folder, _ = command("--apply", "--yes", "--plan-hash", doc["plan_hash"], run_id=rid(2), transport=old)
    assert code == 0, (out, err)
    assert state_of(tmp_path)["contribution_inbox"]["status"] == "skipped" and len(list(gate.inbox.iterdir())) == 1
    assert not [c for c in old.calls if c.endswith(" inbox")]


def test_a_failed_inbox_step_keeps_the_tables_and_exits_one(world, command, gate, tmp_path, monkeypatch):  # noqa: F811
    from sync.pull import inbox

    seed_prod(world)
    monkeypatch.setattr(inbox, "run", lambda *a, **k: {"status": "partial", "pulled": 1, "deleted_on_prod": 0, "failed": 1})
    code, out, err, folder, _ = command(run_id=rid(1))
    assert code == 0
    code, out, err, folder, _ = command("--apply", "--yes", "--plan-hash", report_of(folder)["plan_hash"], run_id=rid(2))
    assert code == 1 and "contribution upload" in err
    assert state_of(tmp_path)["contribution_inbox"] == {"status": "partial", "pulled": 1, "deleted_on_prod": 0, "failed": 1}
