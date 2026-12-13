"""Auth A6 Task 3: the contribution-inbox step of `sync.pull` (`sync/pull/inbox.py`), with LocalTransport (the real gate on a temp tree) and a
temp dev directory. Every path is under pytest's tmp_path: PATH_INGESTION_SOURCE and BASE_PATH are pointed at empty temp "live" directories
for every test, and each test checks at the end that nothing was written there."""
import builtins
import hashlib
import json
import logging
import os
import uuid
from pathlib import Path

import pytest

from sync import config, report
from sync.config import PreconditionError, SyncSettings
from sync.files.transport import GateReply, LocalTransport
from sync.pull import bugreports, inbox, state
from tests.sync.gate_helpers import ENV_NAME, Tree

RUN = "20261207T120000Z-0000000a"
SENTINEL = b"SENTINEL-UPLOAD-BODY-41c7"


def sha(data: bytes) -> str:
    return hashlib.sha256(data).hexdigest()


def inbox_name(i: int, ext: str = "jpg") -> str:
    return f"{uuid.UUID(int=(i + 1) << 96)}.{ext}"


def dev_name_of(name: str, data: bytes) -> str:
    stem, ext = name.rsplit(".", 1)
    return f"contrib-{stem[:8]}-{sha(data)[:12]}.{ext}"


class Killed(BaseException):
    pass


@pytest.fixture(autouse=True)
def live_paths(tmp_path, monkeypatch):
    """The shell's live library and ingestion inbox: temp directories no test may write into."""
    live = tmp_path / "live"
    (live / "inbox").mkdir(parents=True)
    (live / "images").mkdir()
    monkeypatch.setenv("PATH_INGESTION_SOURCE", str(live / "inbox"))
    monkeypatch.setenv("BASE_PATH", str(live / "images"))
    yield live
    assert list((live / "inbox").iterdir()) == [] and list((live / "images").iterdir()) == []


class World:
    def __init__(self, tmp_path: Path, **conf):
        (tmp_path / "prod").mkdir()
        self.tree = Tree(tmp_path / "prod", free_floor_pct="0")
        self.dev = tmp_path / "dev-inbox"
        self.state = tmp_path / "state"
        self.state.mkdir()
        self.settings = SyncSettings("general", {"state_dir": str(self.state), "pull": {"contribution_inbox": {"dev_dir": str(self.dev), **conf}}},
                                     root=tmp_path)
        self.before_verb = None
        self.transport = LocalTransport(ENV_NAME, self.tree.conf_path, self.tree.incoming,
                                        before_verb=lambda line: self.before_verb and self.before_verb(line))

    def prod_file(self, name, data=b"hello", settled=True):
        p = self.tree.inbox / name
        p.write_bytes(data)
        if settled:
            old = p.stat().st_mtime - 3600
            os.utime(p, (old, old))
        return p

    def run(self):
        return inbox.run(self.settings, self.transport, self.state, RUN)

    def ledger(self):
        path = self.state / state.CONTRIBUTION_LEDGER_FILE
        return json.loads(path.read_text()) if path.exists() else None

    def dev_files(self):
        return {p.name: p.read_bytes() for p in sorted(self.dev.iterdir()) if p.is_file()} if self.dev.exists() else {}

    def prod_names(self):
        return sorted(p.name for p in self.tree.inbox.iterdir())

    def verbs(self):
        return [c for c in self.transport.calls]

    def snapshot(self):
        def walk(root):
            return {str(p.relative_to(root)): (p.stat().st_size, p.stat().st_mtime_ns) for p in sorted(root.rglob("*")) if p.is_file()} if root.exists() else {}
        return walk(self.dev), walk(self.tree.inbox), walk(self.state)


@pytest.fixture
def world(tmp_path):
    return World(tmp_path)


def seed(world, n=2, ext="jpg"):
    files = {inbox_name(i, ext): SENTINEL + b"%d" % i for i in range(n)}
    for name, data in files.items():
        world.prod_file(name, data)
    return files


def kill_on(prefix):
    def hook(line):
        if line.startswith(prefix):
            raise Killed()
    return hook


# --- clean pull --------------------------------------------------------------------------------------------------------------------

def test_happy_path_fetches_publishes_under_the_dev_name_records_then_acknowledges(world, caplog):
    caplog.set_level(logging.DEBUG)
    files = seed(world)
    seen_ledger = {}
    world.before_verb = lambda line: line.startswith("delete-verified") and seen_ledger.update(world.ledger())
    assert world.run() == {"status": "done", "pulled": 2, "deleted_on_prod": 2, "failed": 0}
    assert world.dev_files() == {dev_name_of(n, d): d for n, d in files.items()}
    assert seen_ledger == {n: sha(d) for n, d in files.items()}  # written before the prod delete
    assert world.ledger() == {}  # dropped once the gate answered `deleted`
    assert world.prod_names() == []
    assert world.verbs() == ["handshake", "pull-list inbox", "pull-tar inbox", "delete-verified inbox"]
    # nothing hidden is left at the top level of the inbox (ingest_hash_dedup takes every non-directory entry) or in the state directory
    assert not [p for p in world.dev.iterdir() if p.name.startswith(".") and not p.is_dir()]
    assert not [p for p in world.state.iterdir() if p.name.startswith(".")]
    for name, data in files.items():
        assert name not in caplog.text and sha(data) not in caplog.text and name[:8] not in caplog.text


def test_the_bug_report_directory_is_never_touched(world):
    seed(world)
    world.tree.bug.joinpath("20261112T101000Z_" + str(uuid.UUID(int=5)) + ".txt").write_bytes(b"bug")
    world.run()
    assert len(list(world.tree.bug.iterdir())) == 1
    assert all(c == "handshake" or c.endswith(" inbox") for c in world.transport.calls)


def test_temp_files_are_written_under_the_hidden_staging_directory_never_at_the_top_level(world, monkeypatch):
    seed(world, 1)
    parents = []
    real = bugreports._no_clobber

    def spy(tmp, final):
        parents.append((Path(tmp).parent, Path(final).parent))
        return real(tmp, final)

    monkeypatch.setattr(bugreports, "_no_clobber", spy)
    assert world.run()["pulled"] == 1
    assert parents == [(world.dev / inbox.TMP_DIR_NAME, world.dev)]


def test_a_rerun_is_a_noop(world):
    seed(world)
    world.run()
    before = world.snapshot()
    world.transport.calls.clear()
    assert world.run() == {"status": "done", "pulled": 0, "deleted_on_prod": 0, "failed": 0}
    assert world.snapshot() == before
    assert world.verbs() == ["handshake", "pull-list inbox"]


# --- Review Focus 2: killed between publish and acknowledgement ---------------------------------------------------------------------

def test_killed_after_publishing_the_rerun_publishes_nothing_twice_and_acknowledges(world):
    files = seed(world)
    world.before_verb = kill_on("delete-verified")
    with pytest.raises(Killed):
        world.run()
    assert world.ledger() == {n: sha(d) for n, d in files.items()} and len(world.prod_names()) == 2 and len(world.dev_files()) == 2
    world.before_verb = None
    world.transport.calls.clear()
    before = world.dev_files()
    assert world.run() == {"status": "done", "pulled": 0, "deleted_on_prod": 2, "failed": 0}
    assert "pull-tar inbox" not in world.verbs()
    assert world.dev_files() == before and world.prod_names() == [] and world.ledger() == {}


def test_the_ledger_alone_authorises_the_delete_after_ingestion_moved_the_dev_files_away(world):
    """D13: ingest_hash_dedup moves files out of the inbox; the ledger entry alone allows the prod delete, nothing is fetched again."""
    seed(world)
    world.before_verb = kill_on("delete-verified")
    with pytest.raises(Killed):
        world.run()
    for p in list(world.dev.iterdir()):
        if p.is_file():
            p.unlink()  # claimed by an ingestion
    world.before_verb = None
    world.transport.calls.clear()
    assert world.run() == {"status": "done", "pulled": 0, "deleted_on_prod": 2, "failed": 0}
    assert "pull-tar inbox" not in world.verbs() and world.dev_files() == {} and world.prod_names() == []


def test_killed_between_publish_and_ledger_write_costs_only_a_refetch_with_no_second_copy(world, monkeypatch):
    files = seed(world)
    real = inbox.write_ledger
    monkeypatch.setattr(inbox, "write_ledger", lambda *a: (_ for _ in ()).throw(Killed()))
    with pytest.raises(Killed):
        world.run()
    monkeypatch.setattr(inbox, "write_ledger", real)
    assert world.ledger() is None and len(world.prod_names()) == 2  # nothing deleted on prod
    assert world.run() == {"status": "done", "pulled": 2, "deleted_on_prod": 2, "failed": 0}
    assert world.dev_files() == {dev_name_of(n, d): d for n, d in files.items()}  # no `_1` copy
    assert world.prod_names() == []


def test_a_sha_already_in_the_ledger_under_another_name_is_never_fetched_again(world):
    data = SENTINEL + b"dup"
    (world.state / state.CONTRIBUTION_LEDGER_FILE).write_text(json.dumps({inbox_name(7): sha(data)}))
    world.prod_file(inbox_name(1), data)
    assert world.run() == {"status": "done", "pulled": 0, "deleted_on_prod": 1, "failed": 0}
    assert "pull-tar inbox" not in world.verbs() and world.dev_files() == {} and world.prod_names() == []
    assert world.ledger() == {}  # the old name answered `missing`, the new one `deleted`


def test_two_listed_files_with_the_same_bytes_are_fetched_once(world):
    data = SENTINEL + b"same"
    world.prod_file(inbox_name(1), data)
    world.prod_file(inbox_name(2), data)
    assert world.run() == {"status": "done", "pulled": 1, "deleted_on_prod": 2, "failed": 0}
    assert list(world.dev_files().values()) == [data] and world.prod_names() == []


# --- the ledger fails closed (review Important 1) ------------------------------------------------------------------------------------

@pytest.mark.parametrize("content", [
    b"{not json",  # corrupt JSON
    b"\xff\xfe\x00garbage",  # not even text
    b'["00000001-0000-0000-0000-000000000000.jpg"]',  # not an object
    None,  # one invalid entry among valid ones (filled in below)
])
def test_an_unreadable_ledger_stops_the_step_fetches_and_deletes_nothing_and_is_never_overwritten(world, content):
    files = seed(world)
    if content is None:
        good = {inbox_name(5): sha(b"x"), inbox_name(6): sha(b"y")}
        content = json.dumps({**good, "../evil.jpg": sha(b"z")}).encode()
    path = world.state / state.CONTRIBUTION_LEDGER_FILE
    path.write_bytes(content)
    lists, checks = inbox.plan_report(world.settings, world.transport)
    assert lists == {} and checks == [{"id": "contribution_inbox_ledger_unreadable", "status": "attention", "severity": "info",
                                       "detail": "step_stopped_restore_or_remove_the_ledger"}]
    assert world.run() == {"status": "partial", "pulled": 0, "deleted_on_prod": 0, "failed": 1}
    assert path.read_bytes() == content  # the evidence is kept as it was
    assert sorted(world.prod_names()) == sorted(files) and world.dev_files() == {}
    assert not [c for c in world.transport.calls if c.startswith(("pull-tar", "delete-verified"))]
    from sync import report as R
    sec = R.Section(name="pull", tool="sync.pull", checks=checks)
    assert ".jpg" not in R.render_json(R.Document(env="general", run_id=RUN, tool="sync.pull", dry=True, sections=[sec]))


def test_a_missing_ledger_is_a_clean_first_run(world):
    seed(world)
    assert not (world.state / state.CONTRIBUTION_LEDGER_FILE).exists()
    assert world.run() == {"status": "done", "pulled": 2, "deleted_on_prod": 2, "failed": 0}


# --- stale temps and hostile tars (review minors 3, 4) -------------------------------------------------------------------------------

def test_a_kill_between_the_temp_write_and_the_publish_leaves_a_temp_the_next_run_sweeps(world, monkeypatch):
    files = seed(world, 1)
    real_unlink, real_publish = os.unlink, bugreports._no_clobber
    monkeypatch.setattr(os, "unlink", lambda *a, **k: None)  # a hard kill: no `finally` cleanup either
    monkeypatch.setattr(bugreports, "_no_clobber", lambda tmp, final: (_ for _ in ()).throw(Killed()))
    with pytest.raises(Killed):
        world.run()
    monkeypatch.setattr(os, "unlink", real_unlink)
    monkeypatch.setattr(bugreports, "_no_clobber", real_publish)
    for p in world.state.glob(".bugpull-*.tar"):
        p.unlink()  # the tar temp the "kill" left in the state directory (not this test's subject)
    tmp_dir = world.dev / inbox.TMP_DIR_NAME
    stale = [p for p in tmp_dir.iterdir()]
    assert len(stale) == 1 and inbox.TMP_RE.fullmatch(stale[0].name) and world.dev_files() == {}
    old = stale[0].stat().st_mtime - 60
    os.utime(stale[0], (old, old))
    other = tmp_dir / "keep-me.tmp"
    other.write_bytes(b"not ours")
    assert world.run() == {"status": "done", "pulled": 1, "deleted_on_prod": 1, "failed": 0}
    assert sorted(p.name for p in tmp_dir.iterdir()) == ["keep-me.tmp"]  # only the step's own stale temp was swept
    assert list(world.dev_files().values()) == list(files.values())


def test_a_temp_of_the_current_run_is_never_swept(world, tmp_path):
    tmp_dir = tmp_path / "t"
    tmp_dir.mkdir()
    young = tmp_dir / ".bugpull-0123456789ab.tmp"
    young.write_bytes(b"x")
    import time
    inbox._sweep(tmp_dir, time.time() - 3600)
    assert young.exists()


def test_a_hostile_tar_through_the_inbox_step_lands_nothing_and_deletes_nothing(world):
    from tests.sync.gate_helpers import make_tar, special
    import tarfile

    files = seed(world, 2)
    names = sorted(files)

    class Evil(LocalTransport):
        def _run_to_file(self, line, stdin, dest, timeout):
            self.calls.append(line)
            members = [(special("../" + names[0], tarfile.REGTYPE), b"x" * len(files[names[0]])),
                       (special(names[0], tarfile.SYMTYPE, "/etc/passwd"), None),
                       (special(inbox_name(9), tarfile.REGTYPE), files[names[1]]),
                       (special(names[1], tarfile.LNKTYPE, names[0]), None)]
            Path(dest).write_bytes(make_tar(members))
            return GateReply(0, b"", "")

    world.transport = Evil(ENV_NAME, world.tree.conf_path, world.tree.incoming)
    assert world.run() == {"status": "partial", "pulled": 0, "deleted_on_prod": 0, "failed": 2}
    assert "pull-tar inbox" in world.transport.calls and not [c for c in world.transport.calls if c.startswith("delete-verified")]
    assert world.dev_files() == {} and not [p for p in world.dev.rglob("*") if p.is_file()]
    assert not [p for p in world.dev.parent.rglob("*") if "passwd" in p.name or p.name == names[0] and p.parent != world.tree.inbox]
    assert world.ledger() is None and sorted(world.prod_names()) == names


# --- tamper (Review Focus 3) --------------------------------------------------------------------------------------------------------

def test_a_listing_sha_that_differs_from_the_fetched_bytes_is_refused_and_not_deleted(world):
    files = seed(world)
    victim = inbox_name(1)

    def tamper(line):
        if line.startswith("pull-tar"):
            (world.tree.inbox / victim).write_bytes(b"X" * len(files[victim]))  # same size, other bytes

    world.before_verb = tamper
    assert world.run() == {"status": "partial", "pulled": 1, "deleted_on_prod": 1, "failed": 1}
    assert dev_name_of(victim, files[victim]) not in world.dev_files() and victim not in (world.ledger() or {})
    assert world.prod_names() == [victim]
    assert not [p for p in world.dev.rglob("*") if p.is_file() and p.parent.name == inbox.TMP_DIR_NAME]


def test_a_file_that_changes_between_list_and_delete_is_kept_and_pulled_again_later(world):
    files = seed(world)
    victim = inbox_name(0)
    world.before_verb = lambda line: line.startswith("delete-verified") and world.prod_file(victim, b"replaced after the pull")
    assert world.run() == {"status": "partial", "pulled": 2, "deleted_on_prod": 1, "failed": 1}
    assert world.prod_names() == [victim] and (world.tree.inbox / victim).read_bytes() == b"replaced after the pull"
    assert world.ledger() == {victim: sha(files[victim])}  # kept: the gate said mismatch
    world.before_verb = None
    assert world.run() == {"status": "done", "pulled": 1, "deleted_on_prod": 1, "failed": 0}
    assert world.prod_names() == [] and world.ledger() == {}
    assert set(world.dev_files().values()) == set(files.values()) | {b"replaced after the pull"}


class SilentFailure(LocalTransport):
    """delete-verified answers exit 1 with an empty stdout (nothing can be assumed): `act` decides whether the gate really deleted."""

    act = False

    def _run(self, line, stdin, timeout):
        if line.startswith("delete-verified"):
            if self.act:
                super()._run(line, stdin, timeout)
            self.calls.append(line)
            return GateReply(1, b"", "gate: lock_timeout: x\n")
        return super()._run(line, stdin, timeout)


@pytest.mark.parametrize("really_deleted", [False, True])
def test_a_silent_delete_failure_keeps_the_ledger_and_the_next_pull_resends_the_pairs(world, really_deleted):
    files = seed(world)
    t = SilentFailure(ENV_NAME, world.tree.conf_path, world.tree.incoming)
    t.act = really_deleted
    world.transport = t
    res = world.run()
    assert res["status"] == "partial" and res["deleted_on_prod"] == 0 and res["failed"] == 2, (res, t.calls)
    assert world.ledger() == {n: sha(d) for n, d in files.items()}
    world.transport = LocalTransport(ENV_NAME, world.tree.conf_path, world.tree.incoming)
    expected_deleted = 0 if really_deleted else 2  # gone already: the gate answers `missing`, which closes the entry
    pairs = [(s, n) for n, s in world.ledger().items()]
    res = world.run()
    # on failure, show what the gate itself answers for the same pairs now (lock busy, mismatch, ...)
    assert res == {"status": "done", "pulled": 0, "deleted_on_prod": expected_deleted, "failed": 0}, (
        res, world.transport.calls, world.transport.delete_verified(pairs, target="inbox"))
    assert "pull-tar inbox" not in world.transport.calls and world.ledger() == {} and world.prod_names() == []
    assert len(world.dev_files()) == 2


# --- anomalies, caps ---------------------------------------------------------------------------------------------------------------

def test_anomalies_are_never_fetched_and_never_deleted(world):
    good = seed(world, 1)
    world.prod_file("evil.jpg", b"x")
    world.prod_file(".hidden", b"x")
    world.prod_file(str(uuid.UUID(int=9 << 96)) + ".exe", b"x")
    world.prod_file(str(uuid.UUID(int=10 << 96)).upper() + ".jpg", b"x")
    (world.tree.inbox / ".uploading").mkdir()
    lists, checks = inbox.plan_report(world.settings, world.transport)
    assert checks == [{"id": "contribution_inbox_listing", "status": "attention", "severity": "info",
                       "detail": f"to_fetch=1,fetch_bytes={len(list(good.values())[0])},anomalies=4"}]
    assert world.run() == {"status": "done", "pulled": 1, "deleted_on_prod": 1, "failed": 0}
    assert sorted(world.prod_names()) == sorted(["evil.jpg", ".hidden", ".uploading", str(uuid.UUID(int=9 << 96)) + ".exe",
                                                 str(uuid.UUID(int=10 << 96)).upper() + ".jpg"])


def test_the_client_drops_names_outside_the_inbox_rule_even_if_the_gate_lists_them():
    good = inbox_name(1)
    raw = b"".join(b"f\t3\t" + sha(b"abc").encode() + b"\t" + n.encode() + b"\x00" for n in (
        good, "../" + good, good.upper(), inbox_name(2, "exe"), "20261112T101000Z_" + str(uuid.UUID(int=1)) + ".txt", good + "\n", good))
    files, anomalies = inbox.parse_listing(raw)
    assert [f.name for f in files] == [good] and anomalies == 6


def test_extension_size_and_count_caps(tmp_path):
    w = World(tmp_path, allowed_extensions=[".jpg"], max_file_mb=0.0001, max_files=2, max_total_mb=100)  # about 104 bytes per file
    for i in range(4):
        w.prod_file(inbox_name(i), b"abc%d" % i)
    w.prod_file(inbox_name(10, "png"), b"png")
    w.prod_file(inbox_name(11), b"B" * 500)
    lists, checks = inbox.plan_report(w.settings, w.transport)
    assert len(lists["contribution_inbox_to_fetch"]) == 2
    assert checks[0]["detail"] == "to_fetch=2,fetch_bytes=8,not_allowed=1,too_big=1,deferred=2"
    assert w.run() == {"status": "done", "pulled": 2, "deleted_on_prod": 2, "failed": 0}
    assert w.run()["pulled"] == 2  # the deferred ones follow on the next run
    assert sorted(w.prod_names()) == sorted([inbox_name(10, "png"), inbox_name(11)])


def test_the_shipped_caps_and_the_dev_dir_rule_hold_in_every_environment():
    for env in config.ENVIRONMENTS:
        s = config.load_settings(env)
        caps = inbox.caps_from(s)
        assert caps.extensions == (".jpg", ".jpeg", ".png", ".gif", ".webp", ".bmp", ".tif", ".tiff")
        assert caps.max_file == 20 * bugreports.MIB and caps.max_files > 0 and caps.max_total >= caps.max_file
        assert not s.get("pull.contribution_inbox.dev_dir")  # the live default is the shell's PATH_INGESTION_SOURCE, never a tracked path


# --- gate version ------------------------------------------------------------------------------------------------------------------

class OldGate(LocalTransport):
    def handshake(self):
        self.calls.append("handshake")
        return {"environment": ENV_NAME, "version": "1"}


def test_an_old_gate_skips_the_step_with_a_check_and_sends_no_inbox_verb(world):
    seed(world)
    world.transport = OldGate(ENV_NAME, world.tree.conf_path, world.tree.incoming)
    assert inbox.plan_report(world.settings, world.transport) == (
        {}, [{"id": "contribution_inbox_gate_old", "status": "attention", "severity": "info", "detail": "gate_version_below_2"}])
    assert world.run() == {"status": "skipped", "pulled": 0, "deleted_on_prod": 0, "failed": 0}
    assert world.transport.calls == ["handshake", "handshake"] and len(world.prod_names()) == 2


def test_a_known_gate_version_is_not_asked_again(world):
    seed(world, 1)
    assert inbox.run(world.settings, world.transport, world.state, RUN, gate_ok=True)["pulled"] == 1
    assert "handshake" not in world.transport.calls
    assert inbox.run(world.settings, world.transport, world.state, RUN, gate_ok=False)["status"] == "skipped"


class BrokenInboxListing(LocalTransport):
    """A v2 gate whose `pull-list inbox` fails (e.g. the inbox directory is missing on the VPS)."""

    def pull_list(self, target: str = "bug") -> GateReply:
        if target == "inbox":
            self.calls.append("pull-list inbox")
            return GateReply(code=2, err="inbox_dir_missing /srv/memes/general/contributions-inbox")
        return super().pull_list(target)


def test_a_failed_inbox_listing_is_an_attention_check_in_the_dry_run_not_a_stop(world):
    """Final review: the rest of the pull dry run goes on; the check carries a fixed code (no path, no gate text)."""
    seed(world)
    world.transport = BrokenInboxListing(ENV_NAME, world.tree.conf_path, world.tree.incoming)
    lists, checks = inbox.plan_report(world.settings, world.transport, gate_ok=True)
    assert lists == {} and checks == [{"id": "contribution_inbox_listing_failed", "status": "attention", "severity": "info",
                                       "detail": "gate_pull_list_inbox_failed"}]
    assert "srv" not in json.dumps(checks)


def test_a_failed_inbox_listing_fails_the_apply_step_closed(world):
    files = seed(world)
    world.transport = BrokenInboxListing(ENV_NAME, world.tree.conf_path, world.tree.incoming)
    assert inbox.run(world.settings, world.transport, world.state, RUN, gate_ok=True) == {
        "status": "partial", "pulled": 0, "deleted_on_prod": 0, "failed": 1}
    assert sorted(world.prod_names()) == sorted(files) and world.dev_files() == {}
    assert not [c for c in world.transport.calls if c.startswith(("pull-tar", "delete-verified"))]


def test_no_transport_is_skipped():
    assert inbox.run(None, None, None, RUN) == {"status": "skipped", "pulled": 0, "deleted_on_prod": 0, "failed": 0}
    assert inbox.plan_report(None, None) == ({}, [])


# --- dev directory and the staging guard ----------------------------------------------------------------------------------------

def test_without_a_profile_the_target_is_the_tracked_key_else_the_shell_inbox(tmp_path, live_paths):
    assert inbox.dev_dir(SyncSettings("general", {}, root=tmp_path)) == live_paths / "inbox"
    assert inbox.dev_dir(SyncSettings("general", {"pull": {"contribution_inbox": {"dev_dir": "x/y"}}}, root=tmp_path)) == tmp_path / "x" / "y"
    s = SyncSettings("general", {"pull": {"contribution_inbox": {"dev_dir": str(live_paths / "images" / "inbox")}}}, root=tmp_path)
    assert inbox.dev_dir(s) == live_paths / "images" / "inbox"  # BASE_PATH/inbox is the supported convention


@pytest.mark.parametrize("target", ["images", "."])
def test_without_a_profile_the_library_itself_or_a_parent_of_it_is_refused(tmp_path, live_paths, target):
    s = SyncSettings("general", {"pull": {"contribution_inbox": {"dev_dir": str((live_paths / target).resolve())}}}, root=tmp_path)
    with pytest.raises(PreconditionError, match="BASE_PATH"):
        inbox.dev_dir(s)


def test_without_a_profile_and_without_a_shell_inbox_the_target_is_unknown(tmp_path, monkeypatch):
    monkeypatch.delenv("PATH_INGESTION_SOURCE")
    with pytest.raises(PreconditionError, match="PATH_INGESTION_SOURCE"):
        inbox.dev_dir(SyncSettings("general", {}, root=tmp_path))


def staged(tmp_path, dev_dir=None):
    data = {"state_dir": "x"}
    if dev_dir is not None:
        data["pull"] = {"contribution_inbox": {"dev_dir": dev_dir}}
    return SyncSettings("it", data, root=tmp_path, profile="staging")


def test_with_a_profile_only_the_tracked_key_counts_never_the_shell_inbox(tmp_path, live_paths):
    assert inbox.dev_dir(staged(tmp_path, "deploy/staging/state/dev-contributions-inbox")) == \
        tmp_path / "deploy" / "staging" / "state" / "dev-contributions-inbox"
    with pytest.raises(PreconditionError, match="contribution_inbox.dev_dir is not set"):
        inbox.dev_dir(staged(tmp_path))


@pytest.mark.parametrize("where", ["inbox", "inbox/sub", "images", "images/inbox", "."])
def test_with_a_profile_the_live_inbox_or_library_is_refused(tmp_path, live_paths, where):
    with pytest.raises(PreconditionError):
        inbox.dev_dir(staged(tmp_path, str(live_paths / where)))


def test_a_staging_pull_with_the_live_inbox_as_target_writes_nothing_there(tmp_path, live_paths):
    w = World(tmp_path)
    w.settings = SyncSettings("it", {"state_dir": str(w.state), "pull": {"contribution_inbox": {"dev_dir": str(live_paths / "inbox")}}},
                              root=tmp_path, profile="staging")
    seed(w)
    with pytest.raises(PreconditionError):
        inbox.plan_report(w.settings, w.transport)
    assert w.run() == {"status": "partial", "pulled": 0, "deleted_on_prod": 0, "failed": 1}
    assert len(w.prod_names()) == 2  # nothing deleted on prod either (the fixture checks the live inbox stayed empty)


def test_the_profile_needs_the_key_and_the_real_overlay_keeps_it_in_the_staging_state():
    assert "pull.contribution_inbox.dev_dir" in config.PROFILE_KEYS
    s = config.load_settings("it", profile="staging")
    raw = Path(str(s.get("pull.contribution_inbox.dev_dir")))
    assert raw.as_posix() == "deploy/staging/state/dev-contributions-inbox"


# --- dry run, privacy, content never opened ------------------------------------------------------------------------------------

def test_the_dry_run_writes_nothing_and_the_report_holds_ids_and_counts_only(world):
    files = seed(world, 3)
    world.prod_file("secret-sentinel-name.jpg", SENTINEL)
    before = world.snapshot()
    lists, checks = inbox.plan_report(world.settings, world.transport)
    assert world.snapshot() == before and not world.dev.exists()
    ids = sorted(n.split(".")[0] for n in files)
    assert lists == {"contribution_inbox_to_fetch": ids, "contribution_inbox_to_delete_on_prod_after_verified_pull": ids}
    assert checks[0]["detail"].startswith("to_fetch=3,fetch_bytes=") and checks[0]["detail"].endswith("anomalies=1")
    sec = report.Section(name="pull", tool="sync.pull", lists=lists, checks=checks)
    doc = report.Document(env="general", run_id=RUN, tool="sync.pull", dry=True, sections=[sec])
    blob = report.render_json(doc) + report.render_markdown(doc) + report.render_summary(doc)
    for needle in [SENTINEL.decode(), "secret-sentinel-name", ".jpg", "contrib-"] + [sha(d) for d in files.values()] + [sha(d)[:12] for d in files.values()]:
        assert needle not in blob
    assert world.transport.calls == ["handshake", "pull-list inbox"]


def test_the_content_is_never_opened_beyond_hashing(world, monkeypatch):
    seed(world)
    opened = []
    real_open = builtins.open

    def spy(file, *a, **k):
        opened.append(str(file))
        return real_open(file, *a, **k)

    monkeypatch.setattr(builtins, "open", spy)
    assert world.run()["pulled"] == 2
    assert not [p for p in opened if Path(p).resolve().is_relative_to(world.dev.resolve())]
    src = Path(inbox.__file__).read_text(encoding="utf-8")
    for banned in ("open(", "extractall", "extract(", "eval(", "exec(", "subprocess", "PIL", "imghdr", "mimetypes", "zipfile"):
        assert banned not in src, banned
    assert "never opens" in inbox.__doc__.lower()


# --- state and report shapes --------------------------------------------------------------------------------------------------------

def test_pull_state_carries_the_inbox_step_and_old_state_files_stay_readable():
    import datetime as dt

    doc = state.build_state(env="general", run_id=RUN, now=dt.datetime(2026, 12, 7, tzinfo=dt.timezone.utc), snapshot_at="x", snapshot="1:2:",
                            ratings={"mode": "skip", "prod_count": 0, "max_updated_at": None, "keys_sha256": "ab" * 32}, prod_image_ids=0,
                            tables={})
    assert list(doc)[-1] == "contribution_inbox" and doc["contribution_inbox"] == state.skipped_bug_reports()
    assert state.state_problems(doc) == []
    old = {k: v for k, v in doc.items() if k != "contribution_inbox"}  # written before A6
    assert state.state_problems(old) == []
    assert state.state_problems(dict(doc, contribution_inbox={"status": "weird"})) == ["contribution_inbox_shape"]


def test_the_report_accepts_the_inbox_lists_and_the_plan_flag():
    sec = report.Section(name="pull", tool="sync.pull", lists={"contribution_inbox_to_fetch": [str(uuid.UUID(int=1))]},
                         flags={"contribution_inbox": "on"}, structural=True)
    assert sec.lists["contribution_inbox_to_fetch"] == [str(uuid.UUID(int=1))]
