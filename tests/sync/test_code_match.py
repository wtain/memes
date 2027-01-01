"""`sync.code_match`: the dev checkout matches the released commit when nothing relevant to prod differs (H10, D1).

The comparison runs against a throwaway git repository; the last tests read the real Dockerfiles of this repository.
"""
from __future__ import annotations

import subprocess
from pathlib import Path

import pytest

from sync import code_match

REPO = Path(__file__).resolve().parents[2]

BACKEND = """FROM python AS builder
COPY Backend/requirements-backend.txt .
FROM python
COPY --from=builder /app/wheels /wheels
COPY Backend/app ./Backend/app
# COPY not/this ./not
COPY batch/clusterize.py ./batch/clusterize.py
COPY environments ./environments
RUN echo COPY nor/this
"""
MIGRATE = """FROM python
COPY --chown=1000 sync/__init__.py \\
    sync/release.py ./sync/
COPY deploy/prod/sql/roles.*.sql ./sql/
"""


class Repo:
    def __init__(self, root: Path):
        self.root = root

    def git(self, *args) -> str:
        cmd = ["git", "-c", "user.name=t", "-c", "user.email=t@example.invalid", "-c", "core.autocrlf=false",
               "-c", "commit.gpgsign=false", "-C", str(self.root), *args]
        return subprocess.run(cmd, check=True, capture_output=True, text=True).stdout.strip()

    def write(self, path: str, text: str) -> None:
        target = self.root / path
        target.parent.mkdir(parents=True, exist_ok=True)
        target.write_text(text, encoding="utf-8", newline="\n")

    def commit(self) -> str:
        self.git("add", "-A")
        self.git("commit", "-q", "--allow-empty", "-m", "c")
        return self.git("rev-parse", "HEAD")


@pytest.fixture
def repo(tmp_path):
    r = Repo(tmp_path)
    r.git("init", "-q")
    r.write("Dockerfile.backend", BACKEND)
    r.write("Dockerfile.migrate", MIGRATE)
    for path in ("Backend/app/main.py", "batch/clusterize.py", "batch/build_bow.py", "environments/settings.yaml",
                 "environments/Environments.md", "sync/connect.py", "Storage/models.py", "docs/a.md",
                 "deploy/prod/sql/roles.it.sql"):
        r.write(path, "one\n")
    r.write(".gitignore", "*.env\n")
    r.released = r.commit()
    return r


def match(repo, revision=None, head=None):
    return code_match.compare(revision or repo.released, head or repo.git("rev-parse", "HEAD"), root=repo.root)


def test_the_released_commit_matches(repo):
    result = match(repo)
    assert result.ok and result.code == "ok" and result.paths == ()


def test_a_commit_outside_the_relevant_paths_matches_and_names_both_commits(repo):
    repo.write("docs/a.md", "two\n")
    repo.write("batch/build_bow.py", "two\n")
    repo.write("environments/Environments.md", "two\n")
    repo.write("Frontend/app.ts", "two\n")
    head = repo.commit()
    result = match(repo)
    assert result.ok
    assert result.code == f"ok,released={repo.released[:12]},head={head[:12]}"


@pytest.mark.parametrize("path", ["Backend/app/main.py", "Backend/app/new.py", "batch/clusterize.py",
                                  "environments/settings.yaml", "sync/connect.py", "Storage/models.py",
                                  "deploy/prod/sql/roles.it.sql", "Dockerfile.migrate", ".dockerignore"])
def test_a_commit_to_a_relevant_path_is_refused_and_named(repo, path):
    repo.write(path, (MIGRATE if path == "Dockerfile.migrate" else "") + "two\n")
    repo.commit()
    result = match(repo)
    assert not result.ok
    assert result.code.startswith("relevant_paths_differ,")
    assert result.paths == (path,)


def test_a_removed_relevant_file_is_refused(repo):
    (repo.root / "Backend/app/main.py").unlink()
    repo.commit()
    assert match(repo).paths == ("Backend/app/main.py",)


def test_the_released_commit_need_not_be_an_ancestor(repo):
    repo.git("checkout", "-q", "-b", "side")
    repo.write("docs/a.md", "side\n")
    released = repo.commit()
    repo.git("checkout", "-q", "-")
    repo.write("docs/a.md", "main\n")
    repo.commit()
    assert match(repo, revision=released).ok


@pytest.mark.parametrize("path", ["Backend/app/main.py", "Backend/app/untracked.py"])
def test_uncommitted_edits_of_relevant_paths_are_refused(repo, path):
    repo.write(path, "local\n")
    result = match(repo)
    assert not result.ok and result.code == "relevant_paths_dirty,dirty=1" and result.paths == (path,)


def test_a_staged_edit_is_refused(repo):
    repo.write("Storage/models.py", "local\n")
    repo.git("add", "Storage/models.py")
    assert match(repo).paths == ("Storage/models.py",)


def test_ignored_and_irrelevant_local_files_do_not_count(repo):
    repo.write("environments/.env.it.env", "secret\n")
    repo.write("docs/a.md", "local\n")
    repo.write("scratch.txt", "local\n")
    assert match(repo).ok


def test_an_unknown_released_commit_is_refused(repo):
    assert match(repo, revision="b" * 40).code == "revision_unknown"


@pytest.mark.parametrize("revision", ["--output=x", "HEAD", "abc123"])
def test_a_marker_that_is_not_a_full_sha_is_never_passed_to_git(repo, revision):
    assert match(repo, revision=revision).code == "revision_invalid"
    assert not (repo.root / "x").exists()


def test_a_missing_dockerfile_refuses(repo):
    (repo.root / "Dockerfile.migrate").unlink()
    assert match(repo).code == "release_paths_unreadable"


def test_a_directory_that_is_no_repository_refuses(tmp_path):
    (tmp_path / "Dockerfile.backend").write_text(BACKEND, encoding="utf-8")
    (tmp_path / "Dockerfile.migrate").write_text(MIGRATE, encoding="utf-8")
    result = code_match.compare("a" * 40, "a" * 40, root=tmp_path)
    assert not result.ok and result.code == "git_failed"


def test_codes_fit_the_report(repo):
    from sync import report

    repo.write("Backend/app/main.py", "two\n")
    repo.commit()
    for result in (match(repo), match(repo, revision="b" * 40)):
        assert report.scrub_detail(result.code) == result.code


def test_copy_sources_follows_docker_syntax():
    assert code_match.copy_sources(BACKEND) == ["Backend/requirements-backend.txt", "Backend/app",
                                                "batch/clusterize.py", "environments"]
    assert code_match.copy_sources(MIGRATE) == ["sync/__init__.py", "sync/release.py", "deploy/prod/sql/roles.*.sql"]


def test_a_copy_form_that_cannot_be_read_refuses():
    with pytest.raises(ValueError):
        code_match.copy_sources('COPY ["a b", "./"]\n')


def test_every_copy_source_of_the_real_dockerfiles_is_relevant():
    specs = code_match.relevant_pathspecs(REPO)
    for name in ("Dockerfile.backend", "Dockerfile.migrate"):
        for source in code_match.copy_sources((REPO / name).read_text(encoding="utf-8")):
            assert f":(glob){source}" in specs or f":(glob){source}/**" in specs, source
            assert (REPO / source).exists() or list(REPO.glob(source)), source
    for spec in (":(glob)sync/**", ":(glob)Storage/**", ":(glob)Dockerfile.backend", ":(glob).dockerignore",
                 ":(glob)Dockerfile.migrate.dockerignore"):
        assert spec in specs
    assert ":(glob)batch/**" not in specs


def test_the_real_pathspecs_select_the_expected_files():
    cmd = ["git", "-C", str(REPO), "ls-files", "-z", "--", *code_match.relevant_pathspecs(REPO)]
    files = set(subprocess.run(cmd, check=True, capture_output=True, text=True).stdout.split("\0"))
    assert {"Backend/app/main.py", "batch/clusterize.py", "batch/data/taxonomy/taxonomy.yaml", "environments/settings.yaml",
            "Storage/models.py", "sync/connect.py", "deploy/prod/sql/roles.it.sql", "Dockerfile.backend"} <= files
    assert not files & {"batch/build_bow.py", "environments/Environments.md", "backend_api.md", "tests/sync/test_connect.py"}
