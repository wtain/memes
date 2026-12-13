"""POST /api/contributions/uploads (auth A6, Task 1): a contributor's files go to the prod contributions inbox as `<contribution id>.<ext>`,
one `contributions` row of kind `upload` per stored file. Mini app with APP_STAGE=prod over in-memory repositories and a temporary inbox;
no database, no network. The two-worker duplicate race on a real database is in tests/integration/test_contribution_uploads.py, the role
matrix over the real prod app in test_route_roles.py.

Plan: docs/superpowers/plans/2026-12-06-a6-uploads-on-prod.md (Revalidation D1-D10, D21).
"""
import hashlib
import logging
import uuid
from io import BytesIO
from types import SimpleNamespace

import pytest
from fastapi import FastAPI
from fastapi.exceptions import RequestValidationError
from fastapi.testclient import TestClient
from PIL import Image

import config.stage
from Backend.app import observability, stage_policy
from Backend.app.api import contributions as contributions_api
from Backend.app.auth.roles import ANONYMOUS_CALLER, Role
from Backend.app.contributions import constants
from Backend.app.error_handlers import validation_error_handler
from Backend.app.middleware import BodyLimitMiddleware, CONTRIBUTION_UPLOAD_PATH
from Backend.app.services import abuse, contribution_upload_service, inbox_upload_service, upload_validation
from Backend.app.stage_policy import CONTRIBUTOR, DEV_ONLY, ROUTE_POLICY, clear_policy_cache
from Storage.db import get_async_db

from .test_contribution_endpoints import caller_of
from .test_contribution_service import FakeImages, FakeRepo
from .test_people_endpoints import FakeDb

URL = "/api/contributions/uploads"


def _image(fmt="PNG", color=(255, 0, 0), size=(4, 4)):
    buffer = BytesIO()
    Image.new("RGB", size, color).save(buffer, fmt)
    return buffer.getvalue()


RED, BLUE, GREEN = _image(color=(255, 0, 0)), _image(color=(0, 0, 255)), _image(color=(0, 255, 0))


def png(name="meme.png", data=RED):
    return ("files", (name, data, "image/png"))


def sha(data):
    return hashlib.sha256(data).hexdigest()


class UploadRepo(FakeRepo):
    """FakeRepo plus the upload side of ContributionRepository: plain inserts, the digest locks (recorded), the hash lookup."""

    def __init__(self):
        super().__init__()
        self.locks, self.lock_timeouts = [], []

    async def lock_upload_digests(self, user_id, digests, lock_timeout_ms=None):
        self.lock_timeouts.append(lock_timeout_ms)
        self.locks.append((user_id, list(digests)))   # as passed: the real repository sorts (tests/integration/test_contribution_uploads.py)

    async def upload_hashes_present(self, digests):
        return {r.payload["sha256"] for r in self.rows if r.kind == "upload" and r.payload.get("sha256") in set(digests)}

    async def insert_upload(self, user_id, payload, sha256, now, row_id=None):
        row = SimpleNamespace(id=row_id or uuid.uuid4(), user_id=user_id, kind="upload", image_id=None, status="pending",
                              payload=payload, payload_sha256=sha256, superseded_by=None, created_at=now, status_changed_at=now)
        self.rows.append(row)
        return row


class UploadImages(FakeImages):
    def __init__(self):
        super().__init__()
        self.hashes = set()
        self.fail = False

    async def existing_content_hashes(self, hashes):
        if self.fail:
            raise RuntimeError("password authentication failed for user 'secret' at 10.0.0.1")
        return {h for h in hashes if h in self.hashes}


@pytest.fixture
def inbox(tmp_path):
    path = tmp_path / "contributions-inbox"
    path.mkdir()
    return path


@pytest.fixture
def setting(inbox, tmp_path):
    """Stand-in for config.settings inside inbox_upload_service: tests change setting.values."""
    stub = SimpleNamespace(values={"CONTRIBUTIONS_INBOX_PATH": str(inbox), "BASE_PATH": str(tmp_path / "images")})
    stub.get = lambda key, default=None: stub.values.get(key, default)
    return stub


@pytest.fixture(autouse=True)
def _fresh_state():
    clear_policy_cache()
    abuse.reset_limiters()
    yield
    clear_policy_cache()
    abuse.reset_limiters()


def make_client(monkeypatch, setting, repo, images, caller, stage="prod", body_limit=None):
    monkeypatch.setattr(config.stage, "STAGE", stage)
    monkeypatch.setattr(inbox_upload_service, "settings", setting)

    async def resolver(_request):
        return caller

    monkeypatch.setattr(stage_policy, "caller_resolver", resolver)
    monkeypatch.setattr(contributions_api, "ContributionRepository", lambda _db: repo)
    monkeypatch.setattr(contributions_api, "ImageRepository", lambda _db: images)
    clear_policy_cache()
    abuse.reset_limiters()
    app = FastAPI()
    app.add_exception_handler(RequestValidationError, validation_error_handler)
    app.include_router(contributions_api.router, prefix="/api")
    if body_limit is not None:
        monkeypatch.setattr(constants, "upload_max_body_bytes", lambda: body_limit)
        app.add_middleware(BodyLimitMiddleware, path=CONTRIBUTION_UPLOAD_PATH, limit_bytes=constants.upload_max_body_bytes, charge=False,
                           detail="too_large", headers={"Cache-Control": "no-store"}, on_refuse=contributions_api.count_upload_body_refusal)
    db = FakeDb()
    app.dependency_overrides[get_async_db] = lambda: db
    return TestClient(app, base_url="https://testserver")


@pytest.fixture
def world(monkeypatch, setting, inbox):
    repo, images = UploadRepo(), UploadImages()
    who = caller_of(Role.CONTRIBUTOR)
    return SimpleNamespace(repo=repo, images=images, who=who, inbox=inbox, setting=setting,
                           client=make_client(monkeypatch, setting, repo, images, who))


def listing(inbox):
    return sorted(p.name for p in inbox.iterdir() if p.is_file())


# --- policy ----------------------------------------------------------------------------------------------------------------------

def test_the_new_route_is_contributor_and_the_old_one_stays_dev_only():
    assert ROUTE_POLICY[("POST", URL)] == CONTRIBUTOR
    assert ROUTE_POLICY[("POST", "/api/uploads")] == DEV_ONLY


def test_the_prod_route_never_imports_the_dev_only_router_module():
    source = (contributions_api.__file__)
    text = open(source, encoding="utf-8").read() + open(contribution_upload_service.__file__, encoding="utf-8").read()
    assert "Backend.app.api.uploads" not in text and "api.uploads import" not in text


# --- stored ----------------------------------------------------------------------------------------------------------------------

def test_a_stored_file_lands_in_the_inbox_as_id_dot_ext_with_one_upload_row(world):
    response = world.client.post(URL, files=[png("20241108 meme.png")])
    assert response.status_code == 200, response.text
    assert response.headers["cache-control"] == "no-store"
    body = response.json()
    assert body["failed"] == [] and body["total_accepted"] == 1 and body["total_failed"] == 0
    (item,) = body["uploaded"]
    row = world.repo.rows[0]
    assert item == {"index": 0, "original_filename": "20241108 meme.png", "saved_as": f"{row.id}.png", "size_bytes": len(RED),
                    "content_type": "image/png", "status": "accepted", "contribution_id": str(row.id)}
    assert listing(world.inbox) == [f"{row.id}.png"]
    assert (world.inbox / f"{row.id}.png").read_bytes() == RED
    assert [p.name for p in world.inbox.iterdir() if p.is_dir()] == [".uploading"]
    assert list((world.inbox / ".uploading").iterdir()) == []   # nothing half-written is left behind
    assert (row.kind, row.image_id, row.status, row.user_id) == ("upload", None, "pending", world.who.user_id)
    assert row.payload == {"fileName": "20241108 meme.png", "sha256": sha(RED), "size": str(len(RED))}
    assert all(isinstance(v, str) for v in row.payload.values())                  # D2: a flat object of strings
    assert row.payload_sha256 == constants.payload_sha256(row.payload)


def test_each_upload_is_a_new_pending_row_never_a_supersede(world):
    for data in (RED, BLUE, GREEN):
        assert world.client.post(URL, files=[png(data=data)]).json()["total_accepted"] == 1
    assert [r.status for r in world.repo.rows] == ["pending"] * 3 and len({r.id for r in world.repo.rows}) == 3
    assert sorted(listing(world.inbox)) == sorted(f"{r.id}.png" for r in world.repo.rows)


def test_the_digests_of_the_request_are_locked_before_the_duplicate_check(world):
    world.client.post(URL, files=[png("a.png", BLUE), png("b.png", RED), png("c.png", BLUE)])
    assert world.repo.locks == [(world.who.user_id, [sha(BLUE), sha(RED), sha(BLUE)])]


def test_the_original_name_lives_only_in_the_payload_cut_to_120_characters(world):
    hostile = "../../etc/" + "evil‮" + "x" * 300 + ".PNG"
    body = world.client.post(URL, files=[png(hostile)]).json()
    row = world.repo.rows[0]
    name = row.payload["fileName"]
    assert len(name) == 120 and name.endswith(".png") and name.startswith("evil")
    assert "/" not in name and ".." not in name and "‮" not in name
    assert listing(world.inbox) == [f"{row.id}.png"] and body["uploaded"][0]["saved_as"] == f"{row.id}.png"


@pytest.mark.parametrize("raw,ext,expected", [
    ("a\x07b\x00c.png", ".png", "abc.png"),                        # control characters are dropped
    ("..\\..\\x.png", ".png", "x.png"),
    ("CON.png", ".png", "_CON.png"),
    ("", ".jpg", None),                                            # an empty name becomes upload-<8 hex>.jpg
    ("y" * 200 + ". .png", ".png", "y" * 116 + ".png"),             # cut keeps the extension, no trailing dot or space
])
def test_upload_file_name(raw, ext, expected):
    name = contribution_upload_service.upload_file_name(raw, ext)
    assert len(name) <= constants.UPLOAD_FILE_NAME_MAX_CHARS and name.endswith(ext)
    if expected is None:
        assert name.startswith("upload-")
    else:
        assert name == expected


def test_a_jpeg_keeps_its_validated_extension(world):
    body = world.client.post(URL, files=[("files", ("photo.JPEG", _image("JPEG"), "image/jpeg"))]).json()
    row = world.repo.rows[0]
    assert body["uploaded"][0]["saved_as"] == f"{row.id}.jpeg" and listing(world.inbox) == [f"{row.id}.jpeg"]


def test_an_upload_cannot_be_withdrawn(world):
    """D4: the file is in the prod inbox and the pull takes it whatever the row says."""
    made = world.client.post(URL, files=[png()]).json()["uploaded"][0]
    refused = world.client.post(f"/api/contributions/{made['contribution_id']}/withdraw")
    _refused(refused, 409, "not_withdrawable")
    assert world.repo.rows[0].status == "pending"
    mine = world.client.get("/api/contributions/mine", params={"kind": "upload"}).json()["items"]
    assert [(i["kind"], i["imageId"], i["imageUrl"], i["payload"]["size"]) for i in mine] == [("upload", None, None, str(len(RED)))]


# --- duplicates ------------------------------------------------------------------------------------------------------------------

def test_a_duplicate_of_a_prod_image_is_reported_and_nothing_is_written(world):
    world.images.hashes.add(sha(RED))
    body = world.client.post(URL, files=[png("again.png")]).json()
    assert body["uploaded"] == [{"index": 0, "original_filename": "again.png", "saved_as": "again.png", "size_bytes": len(RED),
                                 "content_type": "image/png", "status": "duplicate"}]
    assert world.repo.rows == [] and listing(world.inbox) == []


def test_a_duplicate_already_in_the_inbox_is_reported(world):
    (world.inbox / "someone-else.png").write_bytes(RED)
    body = world.client.post(URL, files=[png()]).json()
    assert body["uploaded"][0]["status"] == "duplicate" and world.repo.rows == []
    assert listing(world.inbox) == ["someone-else.png"]


def test_a_duplicate_of_an_earlier_upload_already_pulled_is_reported(world):
    """D5: the pull deleted the prod copy and prod `images` does not hold it yet; the earlier upload row (any user) still knows it."""
    other = caller_of(Role.CONTRIBUTOR)
    world.repo.rows.append(SimpleNamespace(id=uuid.uuid4(), user_id=other.user_id, kind="upload", image_id=None, status="pending",
                                           payload={"fileName": "x.png", "sha256": sha(RED), "size": "1"}, payload_sha256="h",
                                           superseded_by=None, created_at=contribution_upload_service.datetime.now(
                                               contribution_upload_service.timezone.utc), status_changed_at=None))
    body = world.client.post(URL, files=[png()]).json()
    assert body["uploaded"][0]["status"] == "duplicate" and len(world.repo.rows) == 1 and listing(world.inbox) == []


def test_the_same_file_twice_in_one_request_is_stored_once(world):
    """Review Focus 1 (one batch with the same file twice): one file stored, the other reported as a duplicate."""
    body = world.client.post(URL, files=[png("one.png"), png("two.png")]).json()
    statuses = [(u["index"], u["status"]) for u in body["uploaded"]]
    assert statuses == [(0, "accepted"), (1, "duplicate")]
    assert len(world.repo.rows) == 1 and listing(world.inbox) == [f"{world.repo.rows[0].id}.png"]


# --- per-file failures (permanent) -----------------------------------------------------------------------------------------------

def test_invalid_magic_bytes_and_oversize_are_failed_entries(world, monkeypatch):
    monkeypatch.setattr(upload_validation, "MAX_FILE_SIZE", len(RED) + 10)
    big = _image(size=(64, 64))
    assert len(big) > len(RED) + 10
    body = world.client.post(URL, files=[png("fake.png", b"not a real png" + b"\x00" * 16), png("big.png", big), png("ok.png")]).json()
    reasons = {f["index"]: f["reason"] for f in body["failed"]}
    assert set(reasons) == {0, 1}
    assert "does not match a supported image format" in reasons[0] and "File too large" in reasons[1]
    assert [u["index"] for u in body["uploaded"]] == [2] and body["total_failed"] == 2 and len(world.repo.rows) == 1


def test_a_mislabelled_upload_is_stored_and_recorded_under_its_real_extension(world):
    body = world.client.post(URL, files=[("files", ("meme.jpg", _image("WEBP"), "image/jpeg"))]).json()
    row = world.repo.rows[0]
    assert body["total_failed"] == 0 and body["uploaded"][0]["saved_as"] == f"{row.id}.webp"
    assert body["uploaded"][0]["content_type"] == "image/webp" and row.payload["fileName"] == "meme.webp"
    assert listing(world.inbox) == [f"{row.id}.webp"]


def test_only_failures_write_nothing(world):
    body = world.client.post(URL, files=[("files", ("doc.txt", b"hello", "text/plain"))]).json()
    assert body["uploaded"] == [] and body["total_failed"] == 1 and world.repo.rows == []


# --- request-level refusals (never failed[] entries, D1/D8) -------------------------------------------------------------------------

def _refused(response, status, code):
    assert response.status_code == status, response.text
    assert response.json() == {"detail": code}
    assert response.headers["cache-control"] == "no-store"


def test_too_many_files_is_a_422(world, monkeypatch):
    monkeypatch.setattr(constants, "upload_max_files", lambda: 2)
    _refused(world.client.post(URL, files=[png("a.png", RED), png("b.png", BLUE), png("c.png", GREEN)]), 422, "too_many_files")
    assert world.repo.rows == [] and listing(world.inbox) == []


def test_daily_cap_refuses_the_whole_request_before_any_write(world, monkeypatch):
    monkeypatch.setattr(constants, "upload_daily_cap", lambda: 2)
    assert world.client.post(URL, files=[png(data=RED)]).json()["total_accepted"] == 1
    _refused(world.client.post(URL, files=[png("b.png", BLUE), png("c.png", GREEN)]), 429, "daily_cap")
    assert len(world.repo.rows) == 1 and len(listing(world.inbox)) == 1
    # duplicates and failures do not use the allowance: one new file still fits
    body = world.client.post(URL, files=[png("a.png", RED), png("b.png", BLUE)]).json()
    assert [u["status"] for u in body["uploaded"]] == ["duplicate", "accepted"]
    _refused(world.client.post(URL, files=[png("c.png", GREEN)]), 429, "daily_cap")


def test_the_upload_cap_and_the_notes_cap_are_separate(world, monkeypatch):
    """D9: uploads count against contributions.upload_daily_cap only; notes and flags against contributions.daily_cap only."""
    monkeypatch.setattr("Backend.app.services.contribution_service.daily_cap", lambda: 1)
    monkeypatch.setattr(constants, "upload_daily_cap", lambda: 5)
    img = world.images.add()
    assert world.client.post(URL, files=[png(data=RED), png("b.png", BLUE)]).json()["total_accepted"] == 2
    assert world.client.post("/api/contributions/notes", json={"imageId": str(img), "text": "x"}).status_code == 201
    capped = world.client.post("/api/contributions/notes", json={"imageId": str(world.images.add()), "text": "y"})
    _refused(capped, 429, "daily_cap")
    assert world.client.post(URL, files=[png("c.png", GREEN)]).json()["total_accepted"] == 1


def test_inbox_file_cap_answers_507_inbox_full(world, monkeypatch):
    """Review Focus 4 (D10): the inbox caps stop a contributor uploading for hours before the volume fills."""
    monkeypatch.setattr(constants, "upload_inbox_caps", lambda: (2, 0))
    (world.inbox / "waiting.png").write_bytes(BLUE)
    assert world.client.post(URL, files=[png(data=RED)]).json()["total_accepted"] == 1
    _refused(world.client.post(URL, files=[png("g.png", GREEN)]), 507, "inbox_full")
    assert len(world.repo.rows) == 1


def test_inbox_size_cap_answers_507_inbox_full(world, monkeypatch):
    monkeypatch.setattr(constants, "upload_inbox_caps", lambda: (0, len(RED) + len(BLUE) - 1))
    assert world.client.post(URL, files=[png(data=RED)]).json()["total_accepted"] == 1
    _refused(world.client.post(URL, files=[png("b.png", BLUE)]), 507, "inbox_full")


def test_low_free_space_answers_507_inbox_full(world, monkeypatch):
    usage = SimpleNamespace(total=10, used=10, free=inbox_upload_service.MIN_FREE_BYTES)
    monkeypatch.setattr(inbox_upload_service.shutil, "disk_usage", lambda _p: usage)
    _refused(world.client.post(URL, files=[png()]), 507, "inbox_full")
    assert world.repo.rows == [] and listing(world.inbox) == []


@pytest.mark.parametrize("value", [None, "", "relative/inbox", "MISSING", "BASE"])
def test_an_unusable_inbox_answers_503_inbox_unavailable(world, value, tmp_path):
    world.setting.values["CONTRIBUTIONS_INBOX_PATH"] = {"MISSING": str(tmp_path / "nope"), "BASE": world.setting.values["BASE_PATH"]}.get(value, value)
    (tmp_path / "images").mkdir(exist_ok=True)
    _refused(world.client.post(URL, files=[png()]), 503, "inbox_unavailable")
    assert world.repo.rows == []


def test_the_contributions_inbox_is_never_the_ingestion_inbox_setting(world, tmp_path):
    """The route reads CONTRIBUTIONS_INBOX_PATH only: a set PATH_INGESTION_SOURCE is not a fallback."""
    world.setting.values.pop("CONTRIBUTIONS_INBOX_PATH")
    world.setting.values["PATH_INGESTION_SOURCE"] = str(world.inbox)
    _refused(world.client.post(URL, files=[png()]), 503, "inbox_unavailable")


def test_a_failing_duplicate_lookup_answers_503(world):
    world.images.fail = True
    response = world.client.post(URL, files=[png()])
    _refused(response, 503, "duplicate_check_unavailable")
    assert "secret" not in response.text and listing(world.inbox) == []


def test_a_write_failure_answers_500_and_leaves_no_file_and_no_row(world, monkeypatch):
    calls = []
    real = inbox_upload_service._publish_once

    def flaky(staged, final):
        calls.append(final)
        if len(calls) == 2:
            raise OSError("disk on fire at /srv/secret")
        real(staged, final)

    monkeypatch.setattr(inbox_upload_service, "_publish_once", flaky)
    response = world.client.post(URL, files=[png("a.png", RED), png("b.png", BLUE)])
    _refused(response, 500, "inbox_write_failed")
    assert "secret" not in response.text
    assert listing(world.inbox) == [] and list((world.inbox / ".uploading").iterdir()) == [] and world.repo.rows == []


def test_the_lock_wait_is_bounded_by_the_setting(world, monkeypatch):
    monkeypatch.setattr(constants, "settings", SimpleNamespace(get=lambda key, default=None:
                                                                 0.25 if key == "contributions.upload_lock_timeout_seconds" else default))
    assert world.client.post(URL, files=[png()]).status_code == 200
    assert world.repo.lock_timeouts == [250]


@pytest.mark.parametrize("fail_on", [1, 2])
async def test_a_cancelled_publish_removes_the_files_this_request_published(world, monkeypatch, fail_on):
    import asyncio
    from datetime import datetime, timezone

    from Backend.app.services.contribution_service import ContributionService

    calls = []
    real = inbox_upload_service._publish_once

    def cancelled(staged, final):
        calls.append(final)
        if len(calls) == fail_on:
            raise asyncio.CancelledError()
        real(staged, final)

    monkeypatch.setattr(inbox_upload_service, "_publish_once", cancelled)
    service = contribution_upload_service.ContributionUploadService(ContributionService(world.repo, world.images), world.repo, world.images)
    candidates = [inbox_upload_service.UploadCandidate("a.png", ".png", RED, 0),
                  inbox_upload_service.UploadCandidate("b.png", ".png", BLUE, 1)]
    with pytest.raises(asyncio.CancelledError):
        await service.store(world.who, datetime.now(timezone.utc), candidates)
    assert listing(world.inbox) == [] and world.repo.rows == []


def test_body_over_the_limit_answers_413_too_large(monkeypatch, setting):
    repo = UploadRepo()
    client = make_client(monkeypatch, setting, repo, UploadImages(), caller_of(Role.CONTRIBUTOR), body_limit=1024)
    big = _image("BMP", size=(32, 32))   # uncompressed: about 3 KB
    assert len(big) > 1024
    response = client.post(URL, files=[("files", ("big.bmp", big, "image/bmp"))])
    assert response.status_code == 413 and response.json() == {"detail": "too_large"}
    assert response.headers["cache-control"] == "no-store" and repo.rows == []
    assert client.post(URL, files=[png()]).status_code == 200   # a small body still passes


# --- dev, roles and the rate limit -----------------------------------------------------------------------------------------------

def test_dev_answers_409_before_validation_and_before_any_write_and_charges_nothing(monkeypatch, setting, inbox):
    repo = UploadRepo()
    client = make_client(monkeypatch, setting, repo, UploadImages(), ANONYMOUS_CALLER, stage="dev")
    _refused(client.post(URL, files=[png()]), 409, "contributions_are_made_on_prod")
    _refused(client.post(URL), 409, "contributions_are_made_on_prod")
    assert repo.rows == [] and listing(inbox) == [] and abuse.limiter("contributions")._buckets == {}


@pytest.mark.parametrize("role,status,detail", [("anonymous", 401, "Not authenticated"), ("user", 404, "Not Found")])
def test_below_contributor_gets_the_gates_answer(monkeypatch, setting, inbox, role, status, detail):
    caller = ANONYMOUS_CALLER if role == "anonymous" else caller_of(Role.USER)
    repo = UploadRepo()
    client = make_client(monkeypatch, setting, repo, UploadImages(), caller)
    for kwargs in ({"files": [png()]}, {}):
        response = client.post(URL, **kwargs)
        assert response.status_code == status and response.json() == {"detail": detail}
    assert repo.rows == [] and listing(inbox) == []


@pytest.mark.parametrize("role", [Role.CONTRIBUTOR, Role.ADMIN])
def test_contributor_and_admin_are_served(monkeypatch, setting, role):
    client = make_client(monkeypatch, setting, UploadRepo(), UploadImages(), caller_of(role))
    assert client.post(URL, files=[png()]).json()["total_accepted"] == 1


def test_uploads_share_the_contributions_rate_limit(world):
    assert abuse._number("abuse.contributions_per_min", 0) == 30
    statuses = [world.client.post(URL, files=[("files", ("x.txt", b"x", "text/plain"))]).status_code for _ in range(31)]
    assert statuses[:30] == [200] * 30 and statuses[30] == 429
    assert world.client.post("/api/contributions/notes", json={"imageId": str(uuid.uuid4()), "text": "x"}).status_code == 429


# --- privacy ---------------------------------------------------------------------------------------------------------------------

def test_no_file_name_or_hash_in_logs_or_metrics(world, monkeypatch, caplog):
    from prometheus_client import REGISTRY, generate_latest

    from Backend.app.observability import metrics

    monkeypatch.setattr(observability, "enabled", lambda: True)
    metrics.CONTRIBUTIONS_COUNTER   # created lazily on first access
    caplog.set_level(logging.DEBUG)
    secret_name = "zq-private-holiday.png"
    body = world.client.post(URL, files=[png(secret_name, RED), png("zq-private-copy.png", RED),
                                         png("zq-private-broken.png", b"zq-private-bytes" + b"\x00" * 16)]).json()
    monkeypatch.setattr(constants, "upload_daily_cap", lambda: 1)
    world.client.post(URL, files=[png("zq-private-other.png", BLUE)])    # a request-level refusal (daily_cap)
    row = world.repo.rows[0]
    logs = "\n".join(record.getMessage() + " " + repr(record.args) for record in caplog.records
                     if not record.name.startswith(("httpx", "httpcore")))
    exposition = generate_latest(REGISTRY).decode()
    for secret in ("zq-private", sha(RED), sha(BLUE), str(row.id), str(world.who.user_id)):
        assert secret not in logs, secret
        assert secret not in exposition, secret
    assert body["total_accepted"] == 2 and len(world.repo.rows) == 1   # as on /api/uploads, total_accepted counts duplicates too
    for outcome in ("created", "duplicate", "refused"):
        assert f'contributions_total{{kind="upload",outcome="{outcome}"}}' in exposition, outcome
