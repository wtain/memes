"""A8 task 3: deploy/prod/host/install-web.sh against a temporary tree standing in for /srv/memes (MEMES_SRV override)."""
import io
import os
import shutil
import subprocess
import tarfile
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[2]
SCRIPT = ROOT / "deploy" / "prod" / "host" / "install-web.sh"


def _tool(name):
    path = shutil.which(name)
    if not path:
        return None
    probe = subprocess.run([path, "--version"], capture_output=True, text=True)
    return path if probe.returncode == 0 else None


BASH, TAR = _tool("bash"), _tool("tar")
pytestmark = pytest.mark.skipif(BASH is None or TAR is None, reason="bash/tar not available")


def make_tar(path, members):
    """members: list of (name, kind, data) with kind file|dir|symlink|hardlink."""
    with tarfile.open(path, "w:gz") as tf:
        for name, kind, data in members:
            info = tarfile.TarInfo(name)
            if kind == "dir":
                info.type = tarfile.DIRTYPE
                tf.addfile(info)
            elif kind == "symlink":
                info.type, info.linkname = tarfile.SYMTYPE, data
                tf.addfile(info)
            elif kind == "hardlink":
                info.type, info.linkname = tarfile.LNKTYPE, data
                tf.addfile(info)
            else:
                info.size = len(data)
                info.mode = 0o600
                tf.addfile(info, io.BytesIO(data))
    return path


def good(tmp_path, marker=b"v1"):
    return make_tar(tmp_path / f"web-{marker.decode()}.tar.gz", [
        ("index.html", "file", b"<html>" + marker + b"</html>"),
        ("assets", "dir", None),
        ("assets/app.js", "file", b"x"),
    ])


@pytest.fixture
def srv(tmp_path):
    root = tmp_path / "srv"
    (root / "it").mkdir(parents=True)
    return root


def run(srv, env, tarball):
    return subprocess.run([BASH, str(SCRIPT), env, str(tarball)], capture_output=True, text=True,
                          env={**os.environ, "MEMES_SRV": str(srv)})


def test_extracts_into_a_fresh_directory(srv, tmp_path):
    out = run(srv, "it", good(tmp_path))
    assert out.returncode == 0, out.stderr
    web = srv / "it" / "web"
    assert (web / "index.html").read_bytes() == b"<html>v1</html>"
    assert (web / "assets" / "app.js").is_file()
    assert not (srv / "it" / "web.new").exists()
    assert not (srv / "it" / "web.prev").exists()
    assert out.stdout.count("install-web:") >= 3
    if os.name == "posix":
        assert (web / "index.html").stat().st_mode & 0o777 == 0o644
        assert (web / "assets").stat().st_mode & 0o777 == 0o755


def test_second_run_keeps_the_previous_build_as_web_prev(srv, tmp_path):
    assert run(srv, "it", good(tmp_path, b"v1")).returncode == 0
    assert run(srv, "it", good(tmp_path, b"v2")).returncode == 0
    assert b"v2" in (srv / "it" / "web" / "index.html").read_bytes()
    assert b"v1" in (srv / "it" / "web.prev" / "index.html").read_bytes()
    assert run(srv, "it", good(tmp_path, b"v3")).returncode == 0
    assert b"v2" in (srv / "it" / "web.prev" / "index.html").read_bytes()


def test_stale_web_new_is_discarded(srv, tmp_path):
    (srv / "it" / "web.new").mkdir()
    (srv / "it" / "web.new" / "junk").write_text("x")
    assert run(srv, "it", good(tmp_path)).returncode == 0
    assert not (srv / "it" / "web" / "junk").exists()


def refused(srv, tmp_path, members, needle):
    assert run(srv, "it", good(tmp_path, b"live")).returncode == 0
    bad = make_tar(tmp_path / "bad.tar.gz", members)
    out = run(srv, "it", bad)
    assert out.returncode != 0
    assert needle in out.stderr, out.stderr
    assert b"live" in (srv / "it" / "web" / "index.html").read_bytes()
    assert not (srv / "it" / "web.prev").exists()
    assert not (srv / "it" / "web.new").exists()


def test_archive_without_index_html_is_refused(srv, tmp_path):
    refused(srv, tmp_path, [("assets/app.js", "file", b"x")], "index.html")


def test_nested_index_html_does_not_count(srv, tmp_path):
    refused(srv, tmp_path, [("sub/index.html", "file", b"x")], "index.html")


def test_path_traversal_member_is_refused(srv, tmp_path):
    refused(srv, tmp_path, [("index.html", "file", b"x"), ("../evil", "file", b"x")], "..")


def test_absolute_member_is_refused(srv, tmp_path):
    refused(srv, tmp_path, [("index.html", "file", b"x"), ("/tmp/evil", "file", b"x")], "absolute")


def test_symlink_member_is_refused(srv, tmp_path):
    refused(srv, tmp_path, [("index.html", "file", b"x"), ("link", "symlink", "/etc/passwd")], "not a plain file")


def test_hardlink_member_is_refused(srv, tmp_path):
    refused(srv, tmp_path, [("index.html", "file", b"x"), ("link", "hardlink", "index.html")], "not a plain file")


def test_unknown_environment_and_missing_archive_are_refused(srv, tmp_path):
    assert run(srv, "prod", good(tmp_path)).returncode != 0
    assert run(srv, "it", tmp_path / "nope.tar.gz").returncode != 0
    (tmp_path / "junk").write_text("not a tar")
    assert run(srv, "it", tmp_path / "junk").returncode != 0


def test_script_hygiene():
    assert b"\r" not in SCRIPT.read_bytes()
    assert subprocess.run([BASH, "-n", str(SCRIPT)], capture_output=True).returncode == 0


def test_the_web_directory_itself_never_changes(srv, tmp_path):
    """The edge Caddy bind-mounts web/ itself: a renamed directory would stay invisible to it (A8 final review C1)."""
    if os.name != "posix":
        pytest.skip("inode identity")
    assert run(srv, "it", good(tmp_path, b"v1")).returncode == 0
    before = (srv / "it" / "web").stat().st_ino
    assert run(srv, "it", good(tmp_path, b"v2")).returncode == 0
    assert run(srv, "it", good(tmp_path, b"v3")).returncode == 0
    assert (srv / "it" / "web").stat().st_ino == before
    assert b"v3" in (srv / "it" / "web" / "index.html").read_bytes()


def test_files_of_the_old_build_are_pruned_and_empty_dirs_removed(srv, tmp_path):
    old = make_tar(tmp_path / "old.tar.gz", [("index.html", "file", b"old"), ("assets", "dir", None), ("assets/old-1234.js", "file", b"x"),
                                             ("gone", "dir", None), ("gone/a.txt", "file", b"x")])
    assert run(srv, "it", old).returncode == 0
    assert run(srv, "it", good(tmp_path, b"new")).returncode == 0
    web = srv / "it" / "web"
    assert not (web / "assets" / "old-1234.js").exists()
    assert not (web / "gone").exists()
    assert (web / "assets" / "app.js").is_file()
    assert not [p for p in web.rglob(".install-web*")]


def test_rollback_puts_the_previous_build_back_and_can_be_rolled_back(srv, tmp_path):
    assert run(srv, "it", good(tmp_path, b"v1")).returncode == 0
    assert run(srv, "it", good(tmp_path, b"v2")).returncode == 0
    out = run(srv, "it", "--rollback")
    assert out.returncode == 0, out.stderr
    assert b"v1" in (srv / "it" / "web" / "index.html").read_bytes()
    assert b"v2" in (srv / "it" / "web.prev" / "index.html").read_bytes()
    assert run(srv, "it", "--rollback").returncode == 0
    assert b"v2" in (srv / "it" / "web" / "index.html").read_bytes()


def test_rollback_without_a_previous_build_is_refused(srv, tmp_path):
    assert run(srv, "it", good(tmp_path)).returncode == 0
    out = run(srv, "it", "--rollback")
    assert out.returncode != 0 and "web.prev" in out.stderr


def test_an_owner_name_with_a_space_does_not_hide_a_member_from_the_size_cap(srv, tmp_path):
    path = tmp_path / "spacey.tar.gz"
    with tarfile.open(path, "w:gz") as tf:
        for name, data in (("index.html", b"x"), ("blob", b"0" * 3_000_000)):
            info = tarfile.TarInfo(name)
            info.size, info.uname, info.gname = len(data), "evil name", "evil group"
            tf.addfile(info, io.BytesIO(data))
    out = subprocess.run([BASH, str(SCRIPT), "it", str(path)], capture_output=True, text=True,
                         env={**os.environ, "MEMES_SRV": str(srv), "WEB_MAX_MB": "1"})
    assert out.returncode != 0 and "more than 1 MB" in out.stderr, out.stderr


def test_an_archive_over_the_size_cap_is_refused(srv, tmp_path):
    big = make_tar(tmp_path / "big.tar.gz", [("index.html", "file", b"x"), ("blob", "file", b"0" * 3_000_000)])
    out = subprocess.run([BASH, str(SCRIPT), "it", str(big)], capture_output=True, text=True,
                         env={**os.environ, "MEMES_SRV": str(srv), "WEB_MAX_MB": "1"})
    assert out.returncode != 0 and "more than 1 MB" in out.stderr
    assert not (srv / "it" / "web" / "blob").exists()
