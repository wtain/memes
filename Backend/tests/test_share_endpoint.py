"""Tests for GET /api/share/{image_id}: the link-preview page for pasted meme links."""
import uuid
from unittest.mock import AsyncMock, MagicMock, patch

import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient

from Backend.app.api import share as share_module
from Backend.app.api.share import router as share_router, get_share_repository
from Backend.app.auth.roles import ANONYMOUS_CALLER, Caller, Role
from Backend.app.repositories.image_repository import ShareInfo
from Backend.app.stage_policy import current_caller

app = FastAPI()
app.include_router(share_router, prefix="/api")

IMAGE_ID = str(uuid.uuid4())


def info(**overrides) -> ShareInfo:
    values = dict(filename="secret-client-name.jpg", status="active", flagged=False,
                  width=800, height=600, text=["hello", "world"])
    values.update(overrides)
    return ShareInfo(**values)


@pytest.fixture
def repo():
    repo = AsyncMock()
    repo.get_share_info.return_value = info()
    return repo


@pytest.fixture
def client(repo):
    async def override():
        yield repo

    app.dependency_overrides[get_share_repository] = override
    with patch.object(share_module, "image_exists", return_value=True), \
            patch.object(share_module, "is_prod", return_value=False), \
            patch.object(share_module, "settings", MagicMock(get=MagicMock(return_value=None))):
        with TestClient(app) as c:
            yield c
    app.dependency_overrides.clear()


def test_share_page_has_preview_tags(client):
    r = client.get(f"/api/share/{IMAGE_ID}")
    assert r.status_code == 200
    assert r.headers["content-type"].startswith("text/html")
    assert r.headers["cache-control"] == "public, max-age=300"
    body = r.text
    assert '<meta property="og:title" content="A meme">' in body
    assert '<meta property="og:description" content="hello world">' in body
    assert f'<meta property="og:image" content="http://testserver/api/images/{IMAGE_ID}">' in body
    assert '<meta property="og:image:width" content="800">' in body
    assert '<meta property="og:image:height" content="600">' in body
    assert '<meta name="twitter:card" content="summary_large_image">' in body
    assert f'<meta property="og:url" content="http://testserver/api/share/{IMAGE_ID}">' in body


def test_description_falls_back_when_no_text(client, repo):
    repo.get_share_info.return_value = info(text=[])
    assert 'property="og:description" content="Open this meme"' in client.get(f"/api/share/{IMAGE_ID}").text


def test_description_is_cut_at_200_chars_with_ellipsis(client, repo):
    repo.get_share_info.return_value = info(text=["a" * 500])
    body = client.get(f"/api/share/{IMAGE_ID}").text
    assert 'property="og:description" content="' + "a" * 199 + "…" + '"' in body
    assert share_module._description(["a" * 500]) == "a" * 199 + "…"
    assert len(share_module._description(["a" * 500])) == 200


def test_description_cut_does_not_split_code_points(client, repo):
    repo.get_share_info.return_value = info(text=["😀" * 300])
    r = client.get(f"/api/share/{IMAGE_ID}")
    body = r.content.decode("utf-8")  # raises on a lone surrogate
    assert "😀" * 199 + "…" in body
    assert not any(0xD800 <= ord(ch) <= 0xDFFF for ch in body)


def test_html_is_escaped(client, repo):
    repo.get_share_info.return_value = info(text=["<script>alert(1)</script> \"q\" & 'x'"])
    body = client.get(f"/api/share/{IMAGE_ID}").text
    assert "<script>alert(1)</script>" not in body
    assert "&lt;script&gt;alert(1)&lt;/script&gt; &quot;q&quot; &amp; &#x27;x&#x27;" in body
    assert 'property="og:description" content="&lt;script&gt;' in body


def test_file_name_never_in_body(client):
    assert "secret-client-name" not in client.get(f"/api/share/{IMAGE_ID}").text


def test_size_omitted_when_unknown(client, repo):
    repo.get_share_info.return_value = info(width=None, height=None)
    body = client.get(f"/api/share/{IMAGE_ID}").text
    assert "og:image:width" not in body
    assert "og:image:height" not in body


def test_size_omitted_when_only_one_known(client, repo):
    repo.get_share_info.return_value = info(width=800, height=None)
    body = client.get(f"/api/share/{IMAGE_ID}").text
    assert "og:image:width" not in body


@pytest.mark.parametrize("case", [
    "bad-uuid", "traversal", "unknown", "pending", "rejected", "cut_proposed", "flagged", "file_missing",
])
def test_404_cases(client, repo, case):
    path_id = IMAGE_ID
    exists = True
    if case == "bad-uuid":
        path_id = "not-a-uuid"
    elif case == "traversal":
        path_id = "..%2F.."
    elif case == "unknown":
        repo.get_share_info.return_value = None
    elif case in ("pending", "rejected", "cut_proposed"):
        repo.get_share_info.return_value = info(status=case)
    elif case == "flagged":
        repo.get_share_info.return_value = info(flagged=True)
    elif case == "file_missing":
        exists = False
    with patch.object(share_module, "image_exists", return_value=exists):
        r = client.get(f"/api/share/{path_id}")
    assert r.status_code == 404
    assert r.json() == {"detail": "Not Found"}
    assert "not-a-uuid" not in r.text
    assert "secret-client-name" not in r.text


def test_prod_redirect_is_relative(client):
    with patch.object(share_module, "is_prod", return_value=True), \
            patch.object(share_module, "settings", MagicMock(get=MagicMock(return_value="http://localhost:5174"))):
        body = client.get(f"/api/share/{IMAGE_ID}").text
    assert f'content="0; url=/memes/{IMAGE_ID}"' in body
    assert f'location.replace("/memes/{IMAGE_ID}")' in body
    assert f'<a href="/memes/{IMAGE_ID}">Open this meme</a>' in body
    assert "localhost:5174" not in body


def test_dev_redirect_uses_frontend_origin(client):
    with patch.object(share_module, "settings", MagicMock(get=MagicMock(return_value="http://localhost:5174"))):
        body = client.get(f"/api/share/{IMAGE_ID}").text
    assert f'content="0; url=http://localhost:5174/memes/{IMAGE_ID}"' in body
    assert f'<a href="http://localhost:5174/memes/{IMAGE_ID}">' in body


def test_dev_redirect_relative_when_origin_unset(client):
    body = client.get(f"/api/share/{IMAGE_ID}").text
    assert f'content="0; url=/memes/{IMAGE_ID}"' in body


def test_script_target_neutralises_closing_tag():
    assert "</" not in share_module._script_literal("http://x/</script>")


def test_public_host_used_behind_proxy(repo):
    async def override():
        yield repo

    app.dependency_overrides[get_share_repository] = override
    try:
        with patch.object(share_module, "image_exists", return_value=True), \
                patch.object(share_module, "is_prod", return_value=False), \
                patch.object(share_module, "settings", MagicMock(get=MagicMock(return_value=None))):
            with TestClient(app, base_url="https://memes.example") as c:
                body = c.get(f"/api/share/{IMAGE_ID}").text
    finally:
        app.dependency_overrides.clear()
    assert f'property="og:image" content="https://memes.example/api/images/{IMAGE_ID}"' in body
    assert f'property="og:url" content="https://memes.example/api/share/{IMAGE_ID}"' in body


# --- auth A1: anonymous visitors on prod get an image-only page -------------------------------------------------------------

FIXED_ID = "0b6f7c1e-2d3a-4b5c-8d9e-0f1a2b3c4d5e"
SIGNED_IN = Caller(user_id=uuid.uuid4(), role=Role.USER, display_name="Friend", via="cookie")


def _redirect_page(target: str) -> str:
    """Today's (pre-A1) redirect page, written out by hand: it must not change for dev and signed-in prod callers."""
    return (
        '<!doctype html>\n<html lang="en">\n<head>\n<meta charset="utf-8">\n<title>A meme</title>\n'
        '<meta property="og:type" content="website">\n<meta property="og:site_name" content="Memes">\n'
        '<meta property="og:title" content="A meme">\n<meta property="og:description" content="hello world">\n'
        f'<meta property="og:image" content="http://testserver/api/images/{FIXED_ID}">\n'
        '<meta property="og:image:width" content="800">\n<meta property="og:image:height" content="600">\n'
        f'<meta property="og:url" content="http://testserver/api/share/{FIXED_ID}">\n'
        '<meta name="twitter:card" content="summary_large_image">\n<meta name="twitter:title" content="A meme">\n'
        '<meta name="twitter:description" content="hello world">\n'
        f'<meta name="twitter:image" content="http://testserver/api/images/{FIXED_ID}">\n'
        f'<meta http-equiv="refresh" content="0; url={target}">\n'
        f'<script>location.replace("{target}");</script>\n'
        '</head>\n<body>\n'
        f'<p><a href="{target}">Open this meme</a></p>\n'
        '</body>\n</html>\n'
    )


@pytest.fixture
def as_caller():
    def use(caller):
        async def dependency():
            return caller
        app.dependency_overrides[current_caller] = dependency
    yield use
    app.dependency_overrides.pop(current_caller, None)


@pytest.fixture
def prod(client):
    with patch.object(share_module, "is_prod", return_value=True), \
            patch.object(share_module, "settings", MagicMock(get=MagicMock(return_value="http://localhost:5174"))):
        yield client


def test_dev_page_is_unchanged_byte_for_byte(client):
    with patch.object(share_module, "settings", MagicMock(get=MagicMock(return_value="http://localhost:5174"))):
        r = client.get(f"/api/share/{FIXED_ID}")
    assert r.text == _redirect_page(f"http://localhost:5174/memes/{FIXED_ID}")
    assert r.headers["cache-control"] == "public, max-age=300"
    assert "vary" not in r.headers


@pytest.mark.parametrize("role", [Role.USER, Role.CONTRIBUTOR, Role.ADMIN])
def test_signed_in_prod_caller_keeps_the_redirect_page_byte_for_byte(prod, as_caller, role):
    as_caller(Caller(user_id=uuid.uuid4(), role=role, display_name="Friend", via="cookie"))
    r = prod.get(f"/api/share/{FIXED_ID}")
    assert r.status_code == 200
    assert r.text == _redirect_page(f"/memes/{FIXED_ID}")


def test_anonymous_prod_caller_gets_the_image_only_page(prod, as_caller):
    as_caller(ANONYMOUS_CALLER)
    r = prod.get(f"/api/share/{FIXED_ID}")
    assert r.status_code == 200 and r.headers["content-type"].startswith("text/html")
    body = r.text
    # the same preview tags as the redirect page
    redirect = _redirect_page(f"/memes/{FIXED_ID}")
    for line in redirect.splitlines():
        if line.startswith("<meta property=") or line.startswith("<meta name=\"twitter"):
            assert line in body, line
    assert f'<img src="/api/images/{FIXED_ID}"' in body
    assert f'<a href="/signin?next=/memes/{FIXED_ID}">Sign in to see more</a>' in body
    assert "location.replace" not in body
    assert 'http-equiv="refresh"' not in body
    assert "<script" not in body
    assert "secret-client-name" not in body
    assert "localhost:5174" not in body


def test_anonymous_image_only_page_escapes_the_alt_text(prod, as_caller, repo):
    as_caller(ANONYMOUS_CALLER)
    repo.get_share_info.return_value = info(text=['"><script>alert(1)</script>'])
    body = prod.get(f"/api/share/{FIXED_ID}").text
    assert "<script>alert(1)" not in body
    assert "&quot;&gt;&lt;script&gt;" in body


def test_prod_share_pages_are_private_and_vary_on_the_credentials(prod, as_caller):
    as_caller(ANONYMOUS_CALLER)
    anonymous = prod.get(f"/api/share/{FIXED_ID}")
    as_caller(SIGNED_IN)
    signed_in = prod.get(f"/api/share/{FIXED_ID}")
    for r in (anonymous, signed_in):
        assert r.headers["cache-control"] == "private, max-age=300"
        assert r.headers["vary"] == "Cookie, Authorization"


def test_browse_mode_redirects_anonymous_visitors_too(prod, as_caller, monkeypatch):
    from Backend.app import stage_policy
    as_caller(ANONYMOUS_CALLER)
    monkeypatch.setattr(stage_policy, "settings", MagicMock(get=MagicMock(return_value="browse")))
    assert prod.get(f"/api/share/{FIXED_ID}").text == _redirect_page(f"/memes/{FIXED_ID}")


def test_anonymous_prod_404_is_unchanged(prod, as_caller, repo):
    as_caller(ANONYMOUS_CALLER)
    repo.get_share_info.return_value = None
    r = prod.get(f"/api/share/{FIXED_ID}")
    assert r.status_code == 404 and r.json() == {"detail": "Not Found"}
