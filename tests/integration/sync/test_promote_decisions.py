"""A5-T1 against the two-schema fixture: `contribution_decisions` (class D, global set, upsert by contribution id, never pruned).

Only `ocrdb_test` (via `sync_pair`). Review Focus 4: a decision whose contribution prod no longer holds is shipped without error.
"""
import json
import re

from sync.promote import digest as dg
from tests.integration.sync.test_promote_apply import (command, record, rid, world)  # noqa: F401
from tests.integration.sync.test_promote_globals import committed_of
from tests.integration.sync.test_promote_plan import Side, uid

_ = (command, world)
SHA = "a" * 64


def decide(side: Side, n: int, decision="accepted", comment=None, sha=SHA, at="2026-12-01 10:00:00+00") -> str:
    side.x("insert into contribution_decisions (contribution_id, decision, payload_sha256, comment, decided_at) values (%s, %s, %s, %s, %s)",
           (uid(70_000 + n), decision, sha, comment, at))
    return uid(70_000 + n)


def hashes(conn, keys=None):
    return dg.fetch_global_hashes(conn, "contribution_decisions", keys)


def test_a_decision_is_shipped_and_a_second_promote_is_a_no_op(world, command, tmp_path):
    decide(world.dev_side, 1, "accepted", "thank you")
    decide(world.dev_side, 2, "rejected")
    assert world.prod_side.scalar("select count(*) from contributions") == 0  # no contribution on prod: shipped all the same
    code, out, err, folder = command("--apply", "--yes", "--only", "contribution_decisions", run_id=rid(201))
    assert code == 0, (out, err)
    assert world.prod_side.scalar("select count(*) from contribution_decisions") == 2
    assert hashes(world.prod) == hashes(world.dev)  # row for row equal to dev's
    row = world.prod_side.scalar("select comment from contribution_decisions where contribution_id = %s", (uid(70_001),))
    assert row == "thank you"
    doc = json.loads((folder / "report.json").read_text())
    entry = next(e for e in doc["sections"][0]["entries"] if e["name"] == "contribution_decisions")
    assert entry["added"]["count"] == 2 and entry["overwritten"]["count"] == 0
    assert committed_of(folder)["global_tables"] == ["contribution_decisions"]

    log = record(world.prod)
    before = hashes(world.prod)
    code, out, err, folder = command("--apply", "--yes", "--only", "contribution_decisions", run_id=rid(202))
    assert code == 0, (out, err)
    assert hashes(world.prod) == before
    assert not [s for s in log if re.match(r"\s*(INSERT|UPDATE|DELETE|COPY)", s, re.I)]  # an unchanged table writes nothing
    doc = json.loads((folder / "report.json").read_text())
    entry = next(e for e in doc["sections"][0]["entries"] if e["name"] == "contribution_decisions")
    assert entry["unchanged"]["count"] == 2 and entry["added"]["count"] == 0


def test_a_changed_decision_is_overwritten_and_a_prod_only_row_is_never_deleted(world, command, tmp_path):
    decide(world.dev_side, 1, "accepted", "v2")
    decide(world.prod_side, 1, "rejected", "v1", sha="b" * 64)
    decide(world.prod_side, 9, "accepted")  # prod holds one dev lost (a restored dev): left behind, never deleted
    log = record(world.prod)
    code, out, err, folder = command("--apply", "--yes", "--only", "contribution_decisions", run_id=rid(203))
    assert code == 0, (out, err)
    assert world.prod_side.scalar("select decision from contribution_decisions where contribution_id = %s", (uid(70_001),)) == "accepted"
    assert world.prod_side.scalar("select count(*) from contribution_decisions where contribution_id = %s", (uid(70_009),)) == 1
    assert not [s for s in log if re.match(r"\s*(DELETE|TRUNCATE)", s, re.I)]
    doc = json.loads((folder / "report.json").read_text())
    entry = next(e for e in doc["sections"][0]["entries"] if e["name"] == "contribution_decisions")
    assert entry["overwritten"]["count"] == 1 and entry["left_behind"]["count"] == 1
