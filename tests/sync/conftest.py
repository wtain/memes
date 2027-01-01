import pytest

from sync import code_match


@pytest.fixture(autouse=True)
def clean_checkout(request, monkeypatch):
    """H10 and D1 refuse uncommitted edits of this checkout; only test_code_match (its own repository) looks at real ones."""
    if request.module.__name__.rsplit(".", 1)[-1] != "test_code_match":
        monkeypatch.setattr(code_match, "dirty_paths", lambda specs, root: [])
