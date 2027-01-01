"""The Android release workflow gives every release APK a version code that grows with its version (A8 rehearsal finding 2: without one the
release APKs were versionCode 1, so a phone holding a CI artifact refused the update with "App not installed")."""
import subprocess
import sys
from pathlib import Path

import pytest
import yaml

ROOT = Path(__file__).resolve().parents[2]
SCRIPT = ROOT / "AndroidClient" / "scripts" / "version_code.py"


def run(tag):
    return subprocess.run([sys.executable, str(SCRIPT), tag], capture_output=True, text=True)


@pytest.mark.parametrize("tag,code", [
    ("android-v1.2.3", 1_002_003), ("android-debug-v1.2.3", 1_002_003), ("android-v0.0.7", 7), ("android-v2.0.0", 2_000_000),
])
def test_version_code_of_a_release_tag(tag, code):
    done = run(tag)
    assert (done.returncode, done.stdout.strip()) == (0, str(code)), done.stderr


@pytest.mark.parametrize("tag", ["", "dev", "android-v1.2", "v1.2.3", "android-v1.1000.0", "android-v1.0.1000", "android-v2100.0.0", "android-v0.0.0"])
def test_a_tag_that_cannot_give_a_growing_code_fails(tag):
    done = run(tag)
    assert done.returncode != 0 and done.stdout == ""


def test_both_release_builds_set_the_version_code():
    workflow = yaml.safe_load((ROOT / ".github" / "workflows" / "android-release.yml").read_text(encoding="utf-8"))
    builds = [s for s in workflow["jobs"]["release"]["steps"] if "gradle :app:assemble" in s.get("run", "")]
    assert len(builds) == 2
    for step in builds:
        assert "version_code.py" in step["run"] and "ANDROID_VERSION_CODE=" in step["run"], step["name"]
