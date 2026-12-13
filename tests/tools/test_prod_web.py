"""A8 task 3: tools.prod_web builds the prod SPA with the staging step, tars dist deterministically and prints the scp/ssh lines."""
import inspect
import tarfile
from pathlib import Path

import pytest

from tools import prod_web, staging_steps


def make_dist(out: Path, env: str) -> Path:
    dist = out / env / "dist"
    (dist / "assets").mkdir(parents=True)
    (dist / "index.html").write_text("<html></html>")
    (dist / "assets" / "app.js").write_text("x")
    return dist


@pytest.mark.parametrize("env", ["metal", "general", "it"])
def test_no_build_tars_dist_and_prints_commands(tmp_path, capsys, env):
    make_dist(tmp_path, env)
    assert prod_web.main(["--env", env, "--no-build", "--out", str(tmp_path)]) == 0
    tarball = tmp_path / env / f"web-{env}.tar.gz"
    assert tarball.is_file()
    printed = capsys.readouterr().out
    assert f"scp {tarball.as_posix()} <admin>@<vps>:web-{env}.tar.gz" in printed
    assert f"ssh -t <admin>@<vps> sudo /opt/memes/install-web.sh {env} web-{env}.tar.gz" in printed
    assert f"sudo deploy/prod/host/install-web.sh {env} web-{env}.tar.gz" in printed


def test_tar_layout_is_relative_and_anonymous(tmp_path):
    make_dist(tmp_path, "it")
    prod_web.main(["--env", "it", "--no-build", "--out", str(tmp_path)])
    with tarfile.open(tmp_path / "it" / "web-it.tar.gz") as tf:
        members = tf.getmembers()
    names = [m.name for m in members]
    assert names == sorted(names)
    assert "index.html" in names and "assets/app.js" in names
    for m in members:
        assert not m.name.startswith(("/", "./")) and ".." not in m.name.split("/")
        assert (m.uid, m.gid, m.uname, m.gname, m.mtime) == (0, 0, "", "", 0)
        assert m.isfile() or m.isdir()
        assert m.mode == (0o755 if m.isdir() else 0o644)


def test_tarball_is_deterministic(tmp_path):
    make_dist(tmp_path, "it")
    prod_web.main(["--env", "it", "--no-build", "--out", str(tmp_path)])
    first = (tmp_path / "it" / "web-it.tar.gz").read_bytes()
    prod_web.main(["--env", "it", "--no-build", "--out", str(tmp_path)])
    assert (tmp_path / "it" / "web-it.tar.gz").read_bytes() == first


def test_unknown_env_is_refused(tmp_path):
    for bad in ("prod", "staging", "", "../it"):
        with pytest.raises(SystemExit) as exc:
            prod_web.main(["--env", bad, "--no-build", "--out", str(tmp_path)])
        assert exc.value.code != 0


def test_no_build_without_dist_fails(tmp_path, capsys):
    assert prod_web.main(["--env", "it", "--no-build", "--out", str(tmp_path)]) != 0


def test_dist_without_index_html_is_refused(tmp_path):
    dist = make_dist(tmp_path, "it")
    (dist / "index.html").unlink()
    assert prod_web.main(["--env", "it", "--no-build", "--out", str(tmp_path)]) != 0


def test_build_uses_the_staging_step(tmp_path, monkeypatch):
    seen = {}

    def fake_run(argv, env=None, **kw):
        seen["argv"], seen["env"] = argv, env
        make_dist(tmp_path, "it")

        class R:
            returncode = 0
        return R()

    monkeypatch.setattr(prod_web.subprocess, "run", fake_run)
    assert prod_web.main(["--env", "it", "--out", str(tmp_path)]) == 0
    step = staging_steps.build_web_step(prod_web.ROOT, tmp_path / "it" / "dist", "it")
    assert seen["argv"][1:] == step.argv[1:]
    assert seen["env"]["VITE_STAGE"] == "prod" and seen["env"]["VITE_BACKEND_API_URL"] == ""


@pytest.mark.parametrize("env_name", ["metal", "general", "it"])
def test_the_build_names_the_environment_it_is_for(tmp_path, monkeypatch, env_name):
    seen = {}

    def fake_run(argv, env=None, **kw):
        seen["env"] = env
        make_dist(tmp_path, env_name)

        class R:
            returncode = 0
        return R()

    monkeypatch.setattr(prod_web.subprocess, "run", fake_run)
    assert prod_web.main(["--env", env_name, "--out", str(tmp_path)]) == 0
    assert seen["env"]["VITE_ENV_NAME"] == env_name


def test_tool_never_opens_a_connection():
    source = inspect.getsource(prod_web)
    code = "\n".join(line for line in source.splitlines() if not line.lstrip().startswith(("#", '"', "'")))
    assert "socket" not in code and "paramiko" not in code and "urllib" not in code
    for line in source.splitlines():
        if "subprocess" in line:
            assert "ssh" not in line and "scp" not in line
