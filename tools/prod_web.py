"""Workstation side of the prod web deploy (A8 task 3): `python -m tools.prod_web --env <metal|general|it> [--out DIR] [--no-build]`.

Builds the prod SPA with the same step as the staging stack (tools.staging_steps.build_web_step), packs dist into a deterministic
.tar.gz (relative member names, no owner names, fixed mtime) and prints the copy and install commands for you to run. It opens no
network connection and starts no remote command itself; the installer on the host is deploy/prod/host/install-web.sh.
"""
from __future__ import annotations

import argparse
import gzip
import io
import os
import shutil
import subprocess
import sys
import tarfile
import tempfile
from pathlib import Path

from tools.staging_steps import ROOT, build_web_step

ENVS = ("metal", "general", "it")


def build_dist(dist: Path, env_name: str) -> int:
    step = build_web_step(ROOT, dist, env_name)
    argv = list(step.argv)
    argv[0] = shutil.which(argv[0]) or argv[0]  # pnpm is pnpm.cmd on Windows
    return subprocess.run(argv, env={**os.environ, **step.env}).returncode


def _members(dist: Path):
    for path in sorted(dist.rglob("*"), key=lambda p: p.relative_to(dist).as_posix()):
        yield path, path.relative_to(dist).as_posix()


def make_tarball(dist: Path, tarball: Path) -> None:
    """Deterministic: sorted members, uid/gid 0, no names, mtime 0, modes 755/644, gzip header without a time or file name."""
    buf = io.BytesIO()
    with tarfile.open(fileobj=buf, mode="w", format=tarfile.PAX_FORMAT) as tf:
        for path, name in _members(dist):
            if path.is_symlink() or not (path.is_file() or path.is_dir()):
                raise ValueError(f"{name}: only plain files and directories go into the archive")
            info = tarfile.TarInfo(name)
            info.uid = info.gid = 0
            info.uname = info.gname = ""
            info.mtime = 0
            if path.is_dir():
                info.type, info.mode = tarfile.DIRTYPE, 0o755
                tf.addfile(info)
            else:
                info.size, info.mode = path.stat().st_size, 0o644
                with path.open("rb") as fh:
                    tf.addfile(info, fh)
    tarball.parent.mkdir(parents=True, exist_ok=True)
    with open(tarball, "wb") as raw, gzip.GzipFile(filename="", mode="wb", fileobj=raw, mtime=0) as gz:
        gz.write(buf.getvalue())


def env_arg(value: str) -> str:
    if value not in ENVS:
        raise argparse.ArgumentTypeError(f"unknown environment '{value}' (metal, general, it)")
    return value


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(prog="python -m tools.prod_web", description=__doc__.splitlines()[0])
    parser.add_argument("--env", required=True, type=env_arg)
    parser.add_argument("--out", type=Path, default=Path(tempfile.gettempdir()) / "memes-prod-web",
                        help="work directory; the build goes to <out>/<env>/dist and the archive to <out>/<env>/web-<env>.tar.gz")
    parser.add_argument("--no-build", action="store_true", help="tar the dist directory that is already there")
    args = parser.parse_args(argv)

    env = args.env
    dist = args.out / env / "dist"
    tarball = args.out / env / f"web-{env}.tar.gz"
    if not args.no_build:
        code = build_dist(dist, args.env)
        if code != 0:
            print(f"prod_web: the web build failed (exit {code})", file=sys.stderr)
            return code or 1
    if not (dist / "index.html").is_file():
        print(f"prod_web: {dist / 'index.html'} not found (build first, or drop --no-build)", file=sys.stderr)
        return 1
    make_tarball(dist, tarball)
    name = tarball.name
    print(f"prod_web: archive {tarball.as_posix()} ({tarball.stat().st_size} bytes)")
    print("Run these yourself (nothing was copied or started):")
    print(f"  scp {tarball.as_posix()} <admin>@<vps>:{name}")
    print(f"  ssh -t <admin>@<vps> sudo /opt/memes/install-web.sh {env} {name}")
    print(f"or from a checkout on the host:  sudo deploy/prod/host/install-web.sh {env} {name}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
