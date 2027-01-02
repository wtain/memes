"""The root requirements.txt must pin every package of Backend/requirements-backend.txt at the same version.

The dev backends run from the root venv, while CI and the production image install the backend file, so a shared
pin that differs means dev runs something CI never tested (or `pip install -r requirements.txt` downgrades a
working backend). Dependabot bumps the two files in separate PRs: when this test fails on one of them, change
the other file's pin on the same PR branch.
"""
import re
from pathlib import Path

REPO = Path(__file__).resolve().parents[2]
ROOT_FILE = REPO / "requirements.txt"
BACKEND_FILE = REPO / "Backend" / "requirements-backend.txt"

PIN = re.compile(r"^([A-Za-z0-9][A-Za-z0-9_.\-]*)(?:\[[^\]]*\])?==([^\s;#]+)")


def pins(path):
    found = {}
    for line in path.read_text(encoding="utf-8").splitlines():
        match = PIN.match(line)
        if match:
            found[re.sub(r"[-_.]+", "-", match.group(1)).lower()] = match.group(2)
    return found


def test_parsing_finds_the_pins():
    root, backend = pins(ROOT_FILE), pins(BACKEND_FILE)
    assert len(root) > 100 and len(backend) > 20, "pin parsing broke"
    assert "pyjwt" in root and "pyjwt" in backend, "an extras pin (PyJWT[crypto]) must parse"


def test_every_backend_pin_is_in_the_root_file_at_the_same_version():
    root, backend = pins(ROOT_FILE), pins(BACKEND_FILE)
    missing = sorted(set(backend) - set(root))
    differing = {name: (root[name], backend[name]) for name in backend if name in root and root[name] != backend[name]}
    assert not missing, f"pinned in Backend/requirements-backend.txt but not in requirements.txt: {missing}"
    assert not differing, f"(requirements.txt, Backend/requirements-backend.txt) versions differ: {differing}"
