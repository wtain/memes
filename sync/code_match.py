"""Does the dev checkout run the same prod-relevant code as the released commit? (handshake H10, verify check D1)

Relevant paths are everything `Dockerfile.backend` and `Dockerfile.migrate` COPY into the images (read from the files, so
there is no list to keep up to date), plus `sync/`, `Storage/`, the Dockerfiles and their ignore files. Markdown under
`environments/` is left out. The released commit does not have to be an ancestor of HEAD, but the relevant paths must be
committed. Spec: docs/superpowers/specs/2026-12-28-sync-h10-relevant-paths-design.md.
"""
from __future__ import annotations

import re
import subprocess
from dataclasses import dataclass
from pathlib import Path

from sync.config import REPO_ROOT

DOCKERFILES = ("Dockerfile.backend", "Dockerfile.migrate")
_ALWAYS = ("sync", "Storage", *DOCKERFILES, ".dockerignore", "Dockerfile.migrate.dockerignore")
_EXCLUDED = (":(exclude,glob)environments/**/*.md",)
_FULL_SHA = re.compile(r"^[0-9a-f]{40}$")  # the marker comes from the prod database: nothing else reaches the git command line
SHORT = 12


class _GitError(Exception):
    pass


@dataclass(frozen=True)
class Match:
    ok: bool
    code: str  # lower-case code-like detail, the shape sync/report.py accepts
    paths: tuple = ()  # the repository paths that differ or are dirty: for the console only


def copy_sources(dockerfile: str) -> list[str]:
    """The build-context sources of every COPY/ADD (`--from=` copies come from another stage, not the checkout)."""
    lines = [line for line in dockerfile.splitlines() if not line.lstrip().startswith("#")]
    sources: list[str] = []
    for line in re.sub(r"\\[ \t]*\n", " ", "\n".join(lines) + "\n").splitlines():
        words = line.split()
        if not words or words[0].upper() not in ("COPY", "ADD"):
            continue
        args = words[1:]
        if any(a.startswith("--from=") for a in args):
            continue
        args = [a for a in args if not a.startswith("--")]
        if len(args) < 2 or args[0].startswith(("[", "<<", "$")):
            raise ValueError("unsupported COPY form")
        sources += [a.removeprefix("./").rstrip("/") for a in args[:-1]]
    return sources


def relevant_pathspecs(root: Path = REPO_ROOT) -> list[str]:
    paths: list[str] = []
    for name in DOCKERFILES:
        paths += copy_sources((root / name).read_text(encoding="utf-8"))
    paths += _ALWAYS
    specs: list[str] = []
    for path in dict.fromkeys(paths):
        specs.append(f":(glob){path}")
        if (root / path).is_dir():
            specs[-1] = f":(glob){path}/**"
    return specs + list(_EXCLUDED)


def _git(root: Path, *args: str) -> str:
    try:
        out = subprocess.run(["git", "--no-optional-locks", "-C", str(root), *args], capture_output=True, text=True,
                             encoding="utf-8", errors="replace", timeout=60)
    except (OSError, subprocess.SubprocessError) as exc:
        raise _GitError from exc
    if out.returncode != 0:
        raise _GitError
    return out.stdout


def changed_paths(revision: str, head: str, specs: list[str], root: Path) -> list[str]:
    out = _git(root, "diff", "--name-only", "--no-renames", "-z", revision, head, "--", *specs)
    return sorted(p for p in out.split("\0") if p)


def dirty_paths(specs: list[str], root: Path) -> list[str]:
    """Staged, unstaged and untracked (not ignored) files under the relevant paths."""
    out = _git(root, "status", "--porcelain", "--no-renames", "--untracked-files=all", "-z", "--", *specs)
    return sorted(entry[3:] for entry in out.split("\0") if entry)


def compare(revision: str, head: str, *, root: Path = REPO_ROOT) -> Match:
    """`revision` is the released commit (prod's `memes.revision`), `head` the dev checkout's commit."""
    revision, head = revision.strip().lower(), head.strip().lower()
    try:
        specs = relevant_pathspecs(root)
    except (OSError, ValueError):
        return Match(False, "release_paths_unreadable")
    try:
        if revision != head:
            if not _FULL_SHA.match(revision):
                return Match(False, "revision_invalid")
            _git(root, "rev-parse", "--git-dir")
            try:
                _git(root, "cat-file", "-e", f"{revision}^{{commit}}")
            except _GitError:
                return Match(False, "revision_unknown")
            changed = changed_paths(revision, head, specs, root)
            if changed:
                commits = f"released={revision[:SHORT]},head={head[:SHORT]}"
                return Match(False, f"relevant_paths_differ,{commits},paths={len(changed)}", tuple(changed))
        dirty = dirty_paths(specs, root)
    except _GitError:
        return Match(False, "git_failed")
    if dirty:
        return Match(False, f"relevant_paths_dirty,dirty={len(dirty)}", tuple(dirty))
    if revision == head:
        return Match(True, "ok")
    return Match(True, f"ok,released={revision[:SHORT]},head={head[:SHORT]}")
