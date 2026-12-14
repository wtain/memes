"""Contributor uploads on a real database (auth A6, Task 1): the upload rows of ContributionRepository and the duplicate race of two
gunicorn workers (plan D5), played by two sessions on two connections of ocrdb_test, each with its own transaction.

Rows use random user ids (contributions has no foreign keys) and the committed ones are deleted by those ids only; file contents are
random bytes, so their digests match nothing else in the database; the inbox is a temporary directory.
"""
import asyncio
import hashlib
import os
import time
import uuid
from datetime import datetime, timezone

import pytest
from sqlalchemy import delete, select
from sqlalchemy.ext.asyncio import AsyncSession

from Backend.app.auth.roles import Caller, Role
from Backend.app.contributions import constants
from Backend.app.repositories.contribution_repository import ContributionRepository
from Backend.app.repositories.image_repository import ImageRepository
from Backend.app.services.contribution_service import ContributionError, ContributionService
from Backend.app.services.contribution_upload_service import ContributionUploadService
from Backend.app.services.inbox_upload_service import UploadCandidate
from Storage.models import Contribution

pytestmark = pytest.mark.asyncio(loop_scope="session")
NOW = datetime(2026, 12, 7, 12, 0, tzinfo=timezone.utc)


def caller() -> Caller:
    return Caller(user_id=uuid.uuid4(), role=Role.CONTRIBUTOR, display_name="Reader")


def candidate(data: bytes, index: int = 0) -> UploadCandidate:
    return UploadCandidate(original_filename=f"f{index}.png", ext=".png", data=data, index=index)


async def _cleanup(db_engine, users):
    async with AsyncSession(db_engine) as session:
        await session.execute(delete(Contribution).where(Contribution.user_id.in_([u.user_id for u in users])))
        await session.commit()


async def test_upload_rows_are_plain_inserts_and_counted_by_kind(db_session):
    repo = ContributionRepository(db_session)
    who = caller()
    one = await repo.insert_upload(who.user_id, {"fileName": "a.png", "sha256": "1" * 64, "size": "3"}, "h1", NOW)
    two = await repo.insert_upload(who.user_id, {"fileName": "a.png", "sha256": "2" * 64, "size": "3"}, "h2", NOW)
    await repo.submit(who.user_id, uuid.uuid4(), "note", {"text": "x"}, "h3", NOW)
    for row in (one, two):
        await db_session.refresh(row)
        assert (row.kind, row.image_id, row.status, row.superseded_by) == ("upload", None, "pending", None)
    assert await repo.count_since(who.user_id, NOW, kinds=("upload",)) == 2
    assert await repo.count_since(who.user_id, NOW, kinds=("note", "flag")) == 1
    assert await repo.count_since(who.user_id, NOW) == 3
    # any user's upload row makes a digest known; a note's payload never does
    assert await repo.upload_hashes_present(["1" * 64, "3" * 64]) == {"1" * 64}
    fixed = uuid.uuid4()
    assert (await repo.insert_upload(who.user_id, {"fileName": "b.png", "sha256": "4" * 64, "size": "1"}, "h4", NOW, fixed)).id == fixed


async def test_the_service_on_a_real_session_stores_and_then_reports_a_duplicate(db_session, tmp_path):
    inbox = tmp_path / "inbox"
    inbox.mkdir()
    repo, images = ContributionRepository(db_session), ImageRepository(db_session)
    service = ContributionUploadService(ContributionService(repo, images), repo, images, inbox_resolver=lambda: inbox)
    data = os.urandom(512)
    first = await service.store(caller(), NOW, [candidate(data)])
    assert first[0].status == "accepted" and sorted(p.name for p in inbox.iterdir() if p.is_file()) == [f"{first[0].contribution_id}.png"]
    row = (await db_session.execute(select(Contribution).where(Contribution.id == first[0].contribution_id))).scalar_one()
    assert row.payload == {"fileName": "f0.png", "sha256": hashlib.sha256(data).hexdigest(), "size": "512"}
    (inbox / f"{first[0].contribution_id}.png").unlink()   # the pull took the file: the row alone still makes it a duplicate
    again = await service.store(caller(), NOW, [candidate(data)])
    assert again[0].status == "duplicate"


def _service(session, inbox, gate):
    """A worker's service whose allowance check (after the duplicate check, before any write) waits at `gate`."""
    repo, images = ContributionRepository(session), ImageRepository(session)
    contributions = ContributionService(repo, images)
    real = contributions.upload_allowance

    async def gated(who, now):
        await gate()
        return await real(who, now)

    contributions.upload_allowance = gated
    return ContributionUploadService(contributions, repo, images, inbox_resolver=lambda: inbox)


async def test_two_workers_uploading_the_same_picture_store_it_once(db_engine, tmp_path):
    """Review Focus 1 / D5. Without the digest lock both workers pass the duplicate check before either writes (the gate holds the
    first one until the second arrives, up to 1 s) and both store the file. With it, the second waits for the first one's commit and
    then sees its row."""
    inbox = tmp_path / "inbox"
    inbox.mkdir()
    data = os.urandom(1024)
    users = [caller(), caller()]   # two different people: only the digest lock can serialise them
    arrived, both = [], asyncio.Event()

    async def gate():
        arrived.append(1)
        if len(arrived) == 2:
            both.set()
        try:
            await asyncio.wait_for(both.wait(), 1.0)
        except asyncio.TimeoutError:
            pass

    async def worker(who, delay):
        await asyncio.sleep(delay)
        async with AsyncSession(db_engine, expire_on_commit=False) as session:
            stored = await _service(session, inbox, gate).store(who, NOW, [candidate(data)])
            await asyncio.sleep(0.1)   # the transaction stays open a moment after the write
            await session.commit()
            return stored[0].status

    try:
        statuses = await asyncio.gather(worker(users[0], 0), worker(users[1], 0.05))
        assert sorted(statuses) == ["accepted", "duplicate"], statuses
        assert len([p for p in inbox.iterdir() if p.is_file()]) == 1
        async with AsyncSession(db_engine) as session:
            rows = (await session.execute(select(Contribution).where(Contribution.user_id.in_([u.user_id for u in users])))).scalars().all()
            assert len(rows) == 1
    finally:
        await _cleanup(db_engine, users)


async def test_two_requests_with_the_same_files_in_opposite_order_do_not_deadlock(db_engine, tmp_path):
    """The digest locks are taken in sorted order. Each lock statement is followed by a pause, so taken in request order the two
    workers would each hold one digest and wait for the other's: Postgres would abort one with a deadlock (a 503)."""
    inbox = tmp_path / "inbox"
    inbox.mkdir()
    a, b = os.urandom(700), os.urandom(900)
    users = [caller(), caller()]

    async def no_gate():
        return None

    async def worker(who, files):
        async with AsyncSession(db_engine, expire_on_commit=False) as session:
            real_execute = session.execute

            async def slow_locks(statement, *args, **kwargs):
                result = await real_execute(statement, *args, **kwargs)
                if "pg_advisory_xact_lock" in str(statement):
                    await asyncio.sleep(0.3)
                return result

            session.execute = slow_locks
            stored = await _service(session, inbox, no_gate).store(who, NOW, files)
            await session.commit()
            return sorted(s.status for s in stored)

    try:
        results = await asyncio.wait_for(asyncio.gather(
            worker(users[0], [candidate(a, 0), candidate(b, 1)]),
            worker(users[1], [candidate(b, 0), candidate(a, 1)])), 30)
        assert sorted(results) == [["accepted", "accepted"], ["duplicate", "duplicate"]], results
        assert len([p for p in inbox.iterdir() if p.is_file()]) == 2
    finally:
        await _cleanup(db_engine, users)


async def test_a_request_waiting_past_the_lock_timeout_answers_duplicate_check_unavailable(db_engine, tmp_path, monkeypatch):
    """Review fix (minor 2): another transaction holds a digest's advisory lock; the waiting request gives up after the (here short)
    lock timeout with the fixed 503 code, stores nothing and writes no file."""
    monkeypatch.setattr(constants, "upload_lock_timeout_ms", lambda: 200)
    inbox = tmp_path / "inbox"
    inbox.mkdir()
    data = os.urandom(800)
    holder, waiter = caller(), caller()

    async def no_gate():
        return None

    try:
        async with AsyncSession(db_engine) as held:
            await ContributionRepository(held).lock_upload_digests(holder.user_id, [hashlib.sha256(data).hexdigest()])
            try:
                async with AsyncSession(db_engine, expire_on_commit=False) as session:
                    started = time.monotonic()
                    with pytest.raises(ContributionError) as refused:
                        await asyncio.wait_for(_service(session, inbox, no_gate).store(waiter, NOW, [candidate(data)]), 10)
                    assert refused.value.code == "duplicate_check_unavailable"
                    assert time.monotonic() - started < 5
                    await session.rollback()
                assert [p for p in inbox.iterdir() if p.is_file()] == []
            finally:
                await held.rollback()
    finally:
        await _cleanup(db_engine, [holder, waiter])
