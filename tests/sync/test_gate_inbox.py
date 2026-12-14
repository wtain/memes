"""Auth A6 (plan Task 2, revalidation D11, D12, D13): the gate's contributions inbox.

`pull-list inbox`, `pull-tar inbox` and `delete-verified inbox` behave as the bug-report verbs, on the directory `contributions_inbox_dir`
(default /srv/memes/<env>/contributions-inbox), with the name rule `<lowercase canonical uuid>.<one of the eight upload extensions>` and the
caps `inbox_max_file_mb` (20) and `inbox_max_total_mb` (200). The bytes are untrusted: the gate hashes, lists and tars them, never opens them
as anything else. Deleting is conservative: an exact name inside the inbox, a regular file (never a link or a directory), whose sha256 computed
now equals the one dev sent, unchanged while it was hashed. Everything here runs against a temp tree (no ssh, no shell)."""
import configparser
import io
import os
import stat as stat_mod
import tarfile
import threading
import time

import pytest

from tests.sync.gate_helpers import ROOT, Tree, gate, sha
from sync.files import transport as tr

UUID = "0f0f0f0f-aaaa-4bbb-8ccc-0123456789ab"
NAME = UUID + ".jpg"
OTHER = "1e1e1e1e-aaaa-4bbb-8ccc-0123456789ab.png"
BUG = "20261112T101010Z_0f0f0f0f-aaaa-bbbb-cccc-0123456789ab.txt"


@pytest.fixture
def tree(tmp_path):
    return Tree(tmp_path)


def age(path, hours=1):
    t = time.time() - hours * 3600
    os.utime(path, (t, t), follow_symlinks=False) if os.utime in os.supports_follow_symlinks else os.utime(path, (t, t))


def inbox_file(tree, name, data=b"\xff\xd8\xffJPEG", hours=1):
    p = tree.inbox / name
    p.write_bytes(data)
    age(p, hours)
    return p


def symlink_or_skip(link, target):
    try:
        os.symlink(target, link)
    except (OSError, NotImplementedError):
        pytest.skip("symlinks not available here")


def pairs(*items):
    return b"".join(x.encode() + b"\x00" for pair in items for x in pair)


# ------------------------------------------------------------ the name rule and the configuration


@pytest.mark.parametrize("name", [UUID + "." + ext for ext in ("jpg", "jpeg", "png", "gif", "webp", "bmp", "tif", "tiff")])
def test_the_inbox_name_rule_accepts_a_canonical_uuid_and_the_eight_upload_extensions(name):
    assert gate.INBOX_NAME_RE.fullmatch(name)


@pytest.mark.parametrize("name", [
    UUID.upper() + ".jpg", UUID + ".JPG", UUID + ".svg", UUID + ".jpg.exe", UUID + ".exe", UUID, UUID.replace("-", "") + ".jpg",
    "0f0f0f0f-aaaa-4bbb-8ccc-0123456789a.jpg", "0f0f0f0f-aaaa-4bbb-8ccc-0123456789abc.jpg", "------------------------------------.jpg",
    "0f0f0f0f-aaaa-4bbb-8ccc0-123456789ab.jpg", BUG, ".uploading", "../" + NAME, NAME + "\n", "x" + NAME, NAME + " ", "g" + UUID[1:] + ".jpg",
])
def test_the_inbox_name_rule_refuses_anything_else(name):
    assert not gate.INBOX_NAME_RE.fullmatch(name)


def test_defaults_and_the_default_path():
    assert gate.DEFAULTS["inbox_max_file_mb"] == "20" and gate.DEFAULTS["inbox_max_total_mb"] == "200"
    cp = configparser.ConfigParser()
    cp.read_string("[metal]\n")
    ctx = gate.Context("metal", cp["metal"], io.BytesIO(), io.BytesIO())
    assert ctx.paths["inbox"] == "/srv/memes/metal/contributions-inbox"
    assert ctx.inbox_max_file == 20 * gate.MIB and ctx.inbox_max_total == 200 * gate.MIB


def test_the_example_config_names_the_inbox_keys_with_the_defaults():
    cp = configparser.ConfigParser(interpolation=None, inline_comment_prefixes=("#",))
    cp.read_string((ROOT / "deploy" / "prod" / "gate.conf.example").read_text(encoding="utf-8"))
    section = cp["general"]
    assert section["contributions_inbox_dir"] == "/srv/memes/general/contributions-inbox"
    assert section["inbox_max_file_mb"] == gate.DEFAULTS["inbox_max_file_mb"]
    assert section["inbox_max_total_mb"] == gate.DEFAULTS["inbox_max_total_mb"]


def test_the_gate_version_is_2_so_the_client_can_tell_a_gate_without_the_inbox_verbs():
    assert gate.GATE_VERSION == "2"


@pytest.mark.parametrize("command", ["pull-list inbox inbox", "pull-list bug", "pull-list Inbox", "pull-tar inbox x", "handshake inbox",
                                     "list inbox", "delete-verified inbox --names", "hash inbox", "fetch-backup inbox"])
def test_only_the_three_pull_verbs_take_the_inbox_argument_once(tree, command):
    r = tree.run(command)
    assert r.code == 2 and "bad_args" in r.err


def test_a_missing_inbox_directory_fails_the_inbox_verbs_only(tree):
    os.rmdir(tree.inbox)
    for command in ("pull-list inbox", "pull-tar inbox", "delete-verified inbox"):
        r = tree.run(command)
        assert r.code == 3 and "dir_missing" in r.err and "inbox" in r.err
    assert tree.run("pull-list").code == 0


# ------------------------------------------------------------ pull-list inbox


def test_pull_list_inbox_lists_settled_good_names_and_reports_every_other_entry_as_an_anomaly(tree):
    inbox_file(tree, NAME, b"hello")
    inbox_file(tree, OTHER, b"young", hours=0)  # not settled: silent
    inbox_file(tree, "random-name.jpg")
    upper = "4D4D4D4D-AAAA-4BBB-8CCC-0123456789AB.jpg"  # not the upper case of NAME: Windows file names fold case
    inbox_file(tree, upper)
    inbox_file(tree, BUG)  # a bug-report name is not an inbox name
    inbox_file(tree, ".hiddenfile")
    (tree.inbox / "2e2e2e2e-aaaa-4bbb-8ccc-0123456789ab.gif").mkdir()  # a directory with a good name
    age(tree.inbox / "2e2e2e2e-aaaa-4bbb-8ccc-0123456789ab.gif")
    rows = {r[3]: r for r in tree.run("pull-list inbox").records()}
    assert rows[NAME][:3] == ["f", "5", sha(b"hello")]
    assert rows["random-name.jpg"][0] == "anomaly:name"
    assert rows[upper][0] == "anomaly:name"
    assert rows[BUG][0] == "anomaly:name"
    assert rows[".hiddenfile"][0] == "anomaly:hidden"
    assert rows["2e2e2e2e-aaaa-4bbb-8ccc-0123456789ab.gif"][0] == "anomaly:not_regular:d"
    assert OTHER not in rows
    assert all(r[2] == "" for k, r in rows.items() if k != NAME)  # an anomaly is never hashed: the client never gets a sha256 to fetch it by


def test_pull_list_inbox_skips_the_backend_staging_directory_but_not_a_staging_file(tree):
    (tree.inbox / ".uploading").mkdir()
    (tree.inbox / ".uploading" / NAME).write_bytes(b"half written")
    age(tree.inbox / ".uploading")
    r = tree.run("pull-list inbox")
    assert r.code == 0 and r.records() == []  # neither listed nor an anomaly, and nothing below it is looked at


def test_a_regular_file_named_uploading_is_still_an_anomaly(tree):
    inbox_file(tree, ".uploading")
    assert tree.run("pull-list inbox").records()[0][:1] == ["anomaly:hidden"]


def test_the_staging_directory_rule_is_the_inbox_only(tree):
    (tree.bug / ".uploading").mkdir()
    age(tree.bug / ".uploading")
    assert tree.run("pull-list").records()[0][0] == "anomaly:hidden"


def test_pull_list_inbox_too_big_and_hard_linked_files_are_anomalies(tree):
    tree.write_conf(inbox_max_file_mb="0.001")
    inbox_file(tree, NAME, b"x" * 2000)
    inbox_file(tree, OTHER, b"ok")
    try:
        os.link(tree.inbox / OTHER, tree.root / "elsewhere")
    except OSError:
        pytest.skip("hard links not available here")
    rows = {r[3]: r for r in tree.run("pull-list inbox").records()}
    assert rows[NAME][0] == "anomaly:too_big" and rows[NAME][1] == "2000"
    assert rows[OTHER][0] == "anomaly:nlink"


def test_pull_list_inbox_reports_a_symlink_and_never_reads_through_it(tree, tmp_path):
    (tmp_path / "secret").write_bytes(b"secret")
    symlink_or_skip(tree.inbox / NAME, tmp_path / "secret")
    tree.write_conf(pull_min_age_s="0")  # the age of the link itself cannot be set everywhere
    rows = tree.run("pull-list inbox").records()
    assert rows[0][0] == "anomaly:not_regular:l" and rows[0][2] == ""


def test_the_two_directories_never_mix(tree):
    inbox_file(tree, NAME, b"inbox")
    p = tree.bug / BUG
    p.write_bytes(b"bug")
    age(p)
    assert [r[3] for r in tree.run("pull-list").records()] == [BUG]
    assert [r[3] for r in tree.run("pull-list inbox").records()] == [NAME]


# ------------------------------------------------------------ pull-tar inbox


def test_pull_tar_inbox_returns_the_named_files_and_nothing_else(tree):
    inbox_file(tree, NAME, b"hello")
    inbox_file(tree, OTHER, b"other")
    r = tree.run("pull-tar inbox", (NAME + "\x00").encode())
    assert r.code == 0, r.err
    with tarfile.open(fileobj=io.BytesIO(r.out), mode="r:") as tar:
        members = tar.getmembers()
        assert [m.name for m in members] == [NAME] and members[0].isreg()
        assert tar.extractfile(members[0]).read() == b"hello"


@pytest.mark.parametrize("name", [BUG, "../" + NAME, UUID.upper() + ".jpg", UUID + ".svg", ".uploading", ".uploading/" + NAME, NAME + "\n"])
def test_pull_tar_inbox_validates_names_against_the_inbox_rule(tree, name):
    inbox_file(tree, NAME)
    r = tree.run("pull-tar inbox", name.encode() + b"\x00")
    assert r.code == 2 and r.out == b""


def test_pull_tar_without_inbox_still_uses_the_bug_report_rule(tree):
    inbox_file(tree, NAME)
    r = tree.run("pull-tar", (NAME + "\x00").encode())
    assert r.code == 2 and r.out == b""


def test_pull_tar_inbox_refuses_a_missing_name_a_link_a_directory_and_the_caps_before_writing(tree, tmp_path):
    assert tree.run("pull-tar inbox", (NAME + "\x00").encode()).code == 1
    (tree.inbox / OTHER).mkdir()
    r = tree.run("pull-tar inbox", (OTHER + "\x00").encode())
    assert r.code == 1 and r.out == b""
    (tmp_path / "t").write_text("t")
    symlink_or_skip(tree.inbox / NAME, tmp_path / "t")
    r = tree.run("pull-tar inbox", (NAME + "\x00").encode())
    assert r.code == 1 and r.out == b""
    os.unlink(tree.inbox / NAME)
    inbox_file(tree, NAME, b"x" * 2000)
    tree.write_conf(inbox_max_file_mb="0.001")
    r = tree.run("pull-tar inbox", (NAME + "\x00").encode())
    assert r.code == 3 and r.out == b"" and "file_too_big" in r.err


def test_pull_tar_inbox_total_cap(tree):
    third = "3c3c3c3c-aaaa-4bbb-8ccc-0123456789ab.webp"
    for n in (NAME, third):
        inbox_file(tree, n, b"x" * 1500)
    tree.write_conf(inbox_max_total_mb="0.002")  # 2097 bytes: one file fits, two do not
    assert tree.run("pull-tar inbox", (NAME + "\x00").encode()).code == 0
    r = tree.run("pull-tar inbox", (NAME + "\x00" + third + "\x00").encode())
    assert r.code == 3 and r.out == b"" and "pull_too_big" in r.err


def test_the_inbox_caps_do_not_change_the_bug_report_caps(tree):
    p = tree.bug / BUG
    p.write_bytes(b"x" * 2000)
    age(p)
    tree.write_conf(inbox_max_file_mb="0.001", inbox_max_total_mb="0.001")
    assert tree.run("pull-tar", (BUG + "\x00").encode()).code == 0


# ------------------------------------------------------------ delete-verified inbox


def test_delete_verified_inbox_deletes_on_a_matching_hash_keeps_a_mismatch_and_treats_missing_as_done(tree):
    third = "3c3c3c3c-aaaa-4bbb-8ccc-0123456789ab.webp"
    inbox_file(tree, NAME, b"AAA")
    inbox_file(tree, OTHER, b"replaced after the pull")
    r = tree.run("delete-verified inbox", pairs((sha(b"AAA"), NAME), (sha(b"what was pulled"), OTHER), (sha(b"gone"), third)))
    assert r.code == 1 and r.records() == [["deleted", NAME], ["mismatch", OTHER], ["missing", third]]
    assert not (tree.inbox / NAME).exists() and (tree.inbox / OTHER).read_bytes() == b"replaced after the pull"


def test_delete_verified_inbox_exit_0_when_everything_is_deleted_or_missing(tree):
    inbox_file(tree, NAME, b"AAA")
    r = tree.run("delete-verified inbox", pairs((sha(b"AAA"), NAME), (sha(b"x"), OTHER)))
    assert r.code == 0 and r.records() == [["deleted", NAME], ["missing", OTHER]]


def test_delete_verified_inbox_keeps_a_file_that_changes_while_it_is_hashed(tree, monkeypatch):
    p = inbox_file(tree, NAME, b"AAA")
    real = gate.hash_fd

    def hash_then_change(fd):
        result = real(fd)  # the hash of what dev pulled ...
        with open(p, "ab") as fh:  # ... and meanwhile the file grew
            fh.write(b"more")
        return result

    monkeypatch.setattr(gate, "hash_fd", hash_then_change)
    r = tree.run("delete-verified inbox", pairs((sha(b"AAA"), NAME)))
    assert r.code == 1 and r.records() == [["mismatch", NAME]] and p.read_bytes() == b"AAAmore"


@pytest.mark.parametrize("verb, directory, name", [("delete-verified inbox", "inbox", NAME), ("delete-verified", "bug", BUG)])
def test_delete_verified_keeps_a_file_when_another_file_was_hashed_under_its_name(tree, monkeypatch, tmp_path, verb, directory, name):
    """A swap between the lstat and the open (another inode with the sent bytes is read, then the original is back) must not delete
    the original: the hashed descriptor has to be the file that is unlinked. (The gate before A6 deleted it: both directories now check.)"""
    p = getattr(tree, directory) / name
    p.write_bytes(b"the real file")
    decoy = tmp_path / "decoy"
    decoy.write_bytes(b"what dev pulled")
    real_open = gate.Dir.open

    def open_the_decoy(self, n, flags, mode=0o644):
        if n == name and self.path == str(getattr(tree, directory)):
            return os.open(str(decoy), os.O_RDONLY | getattr(os, "O_BINARY", 0))
        return real_open(self, n, flags, mode)

    monkeypatch.setattr(gate.Dir, "open", open_the_decoy)
    r = tree.run(verb, pairs((sha(b"what dev pulled"), name)))
    assert r.code == 1 and r.records() == [["mismatch", name]] and p.read_bytes() == b"the real file"


def test_delete_verified_inbox_never_follows_a_symlink_and_never_deletes_a_directory(tree, tmp_path):
    (tree.inbox / OTHER).mkdir()
    r = tree.run("delete-verified inbox", pairs((sha(b""), OTHER)))
    assert r.code == 1 and r.records() == [["not_regular", OTHER]] and (tree.inbox / OTHER).is_dir()
    target = tmp_path / "t.jpg"
    target.write_bytes(b"secret")
    symlink_or_skip(tree.inbox / NAME, target)
    r = tree.run("delete-verified inbox", pairs((sha(b"secret"), NAME)))
    assert r.code == 1 and r.records() == [["not_regular", NAME]] and target.exists() and os.path.islink(tree.inbox / NAME)


@pytest.mark.parametrize("stdin", [
    pairs(("nothex", NAME)), pairs(("0" * 64, "../" + NAME)), pairs(("0" * 64, BUG)), pairs(("0" * 64, ".uploading")),
    pairs(("0" * 64, UUID.upper() + ".jpg")), ("0" * 64 + "\x00").encode(), pairs(("0" * 64, NAME), ("1" * 64, NAME)),
    pairs(("0" * 64, ".uploading/" + NAME)),
])
def test_delete_verified_inbox_refuses_malformed_input_before_any_delete(tree, stdin):
    inbox_file(tree, NAME, b"AAA")
    assert tree.run("delete-verified inbox", stdin).code == 2
    assert (tree.inbox / NAME).exists()


def test_delete_verified_inbox_refuses_the_whole_call_when_one_pair_is_bad(tree):
    inbox_file(tree, NAME, b"AAA")
    r = tree.run("delete-verified inbox", pairs((sha(b"AAA"), NAME), (sha(b"x"), BUG)))
    assert r.code == 2 and r.out == b"" and (tree.inbox / NAME).exists()


def test_delete_verified_without_inbox_never_touches_the_inbox(tree):
    inbox_file(tree, NAME, b"AAA")
    r = tree.run("delete-verified", pairs((sha(b"AAA"), NAME)))
    assert r.code == 2 and (tree.inbox / NAME).exists()


def test_delete_verified_inbox_never_touches_the_staging_directory(tree):
    (tree.inbox / ".uploading").mkdir()
    staged = tree.inbox / ".uploading" / NAME
    staged.write_bytes(b"AAA")
    r = tree.run("delete-verified inbox", pairs((sha(b"AAA"), NAME)))
    assert r.code == 0 and r.records() == [["missing", NAME]] and staged.exists()


def test_the_inbox_verbs_run_as_a_process(tree):
    inbox_file(tree, NAME, b"hello")
    r = tree.run_subprocess("pull-list inbox")
    assert r.code == 0 and r.records() == [["f", "5", sha(b"hello"), NAME]]
    r = tree.run_subprocess("delete-verified inbox", pairs((sha(b"hello"), NAME)))
    assert r.code == 0 and r.records() == [["deleted", NAME]]


# ------------------------------------------------------------ the client side (sync/files/transport.py)


class Recorder:
    def __init__(self):
        self.calls = []

    def run(self, command, stdin, timeout):
        self.calls.append((command, stdin))
        return 0, b"", b""

    def run_file(self, command, stdin, dest, timeout):
        self.calls.append((command, stdin))
        return 0, b""


def ssh_transport():
    rec = Recorder()
    return tr.SshTransport("/usr/bin/ssh", "/usr/bin/sftp", "memes-prod-general-sync", "memes-prod-general-up",
                           runner=rec.run, file_runner=rec.run_file), rec


def test_the_transport_sends_the_target_after_the_verb(tmp_path):
    t, rec = ssh_transport()
    t.pull_list()
    t.pull_list(target="inbox")
    t.pull_tar([NAME], tmp_path / "x.tar", target="inbox")
    t.delete_verified([(sha(b"a"), NAME)], target="inbox")
    t.pull_tar([BUG], tmp_path / "y.tar")
    t.delete_verified([(sha(b"a"), BUG)], target="bug")
    lines = [c[0][-1] for c in rec.calls]
    assert lines == ["pull-list", "pull-list inbox", "pull-tar inbox", "delete-verified inbox", "pull-tar", "delete-verified"]
    assert rec.calls[2][1] == (NAME + "\x00").encode()
    assert rec.calls[3][1] == (sha(b"a") + "\x00" + NAME + "\x00").encode()


@pytest.mark.parametrize("target", ["", "Inbox", "inbox --names", "images", None, "bug inbox"])
def test_the_transport_refuses_an_unknown_target_before_a_process_starts(target, tmp_path):
    t, rec = ssh_transport()
    for call in (lambda: t.pull_list(target=target), lambda: t.pull_tar([NAME], tmp_path / "x", target=target),
                 lambda: t.delete_verified([], target=target)):
        with pytest.raises(tr.GateFailure) as exc:
            call()
        assert exc.value.code == "bad_target"
    assert rec.calls == []


def test_the_local_transport_runs_the_inbox_cycle_against_the_real_gate(tree, tmp_path):
    inbox_file(tree, NAME, b"hello")
    t = tr.LocalTransport("general", tree.conf_path, tree.incoming)
    listed = t.pull_list(target="inbox")
    assert listed.ok and listed.out == ("f\t5\t%s\t%s\x00" % (sha(b"hello"), NAME)).encode()
    dest = tmp_path / "pulled.tar"
    assert t.pull_tar([NAME], dest, target="inbox").ok
    with tarfile.open(dest, mode="r:") as tar:
        assert [m.name for m in tar.getmembers()] == [NAME]
    done = t.delete_verified([(sha(b"hello"), NAME)], target="inbox")
    assert done.ok and done.out == ("deleted\t%s\x00" % NAME).encode()
    assert t.calls == ["pull-list inbox", "pull-tar inbox", "delete-verified inbox"]
    assert t.handshake()["version"] == "2"


# ------------------------------------------------------------ a FIFO swapped in under a listed name (review of Task 2, Important 1)


class _LooksRegular:
    """The lstat of a FIFO dressed as an old regular file: what the gate sees when the swap happens right after its lstat."""

    def __init__(self, real):
        for field in ("st_ino", "st_dev", "st_uid", "st_gid", "st_atime", "st_ctime", "st_atime_ns", "st_ctime_ns"):
            setattr(self, field, getattr(real, field))
        self.st_mode, self.st_nlink, self.st_size = stat_mod.S_IFREG | 0o644, 1, 0
        self.st_mtime = time.time() - 3600
        self.st_mtime_ns = int(self.st_mtime * 1e9)


def _without_hanging(func, seconds=10):
    box = {}
    worker = threading.Thread(target=lambda: box.update(result=func()), daemon=True)
    worker.start()
    worker.join(seconds)
    assert not worker.is_alive(), "the gate blocked opening a FIFO"
    return box["result"]


@pytest.mark.skipif(not hasattr(os, "mkfifo"), reason="FIFOs need a POSIX system (the staging host container checks this on Linux)")
@pytest.mark.parametrize("directory, name, suffix", [("inbox", NAME, " inbox"), ("bug", BUG, "")])
def test_a_fifo_swapped_in_after_the_lstat_never_blocks_a_verb(tree, monkeypatch, directory, name, suffix):
    fifo = getattr(tree, directory) / name
    os.mkfifo(fifo)
    real_lstat = gate.Dir.lstat
    monkeypatch.setattr(gate.Dir, "lstat", lambda self, n: _LooksRegular(real_lstat(self, n)) if n == name else real_lstat(self, n))
    listed = _without_hanging(lambda: tree.run("pull-list" + suffix))
    assert listed.code == 0 and listed.records() == [["anomaly:unreadable", "0", "", name]]
    tarred = _without_hanging(lambda: tree.run("pull-tar" + suffix, (name + "\x00").encode()))
    assert tarred.code == 1 and "not_regular" in tarred.err
    deleted = _without_hanging(lambda: tree.run("delete-verified" + suffix, pairs((sha(b""), name))))
    assert deleted.code == 1 and deleted.records() == [["not_regular", name]]
    assert stat_mod.S_ISFIFO(os.lstat(fifo).st_mode)  # kept
