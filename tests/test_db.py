import asyncio
from datetime import timedelta
from unittest.mock import AsyncMock
from uuid import uuid4

import pytest
from alembic import command
from alembic.config import Config
from fastapi.testclient import TestClient
from pydantic import SecretStr
from sqlalchemy import select, update
from sqlalchemy.engine import make_url
from sqlalchemy.exc import DBAPIError, IntegrityError

from backend.config import Settings
from backend.db import actions, jobs
from backend.db.ingestion import Poller, ingest
from backend.db.models import Action, Conversation, Event, Shipment, Tenant
from backend.db.store import Store, now
from backend.main import app
from backend.tms.exceptions import Permanent, Transient, UncertainWrite
from backend.tms.models import NDR, Return, WriteResult


@pytest.fixture(scope="module")
def migrated():
    cfg = Settings()
    if not cfg.test_database_url:
        pytest.skip("Requires dedicated ndr_test PostgreSQL")
    url = cfg.test_database_url.get_secret_value()
    if make_url(url).database != "ndr_test" or cfg.database_url == cfg.test_database_url:
        pytest.fail("Refusing non-test database")
    with pytest.MonkeyPatch.context() as patch:
        patch.setenv("DATABASE_URL", url)
        patch.setenv("POLLING_ENABLED", "false")
        command.upgrade(Config("alembic.ini"), "head")
        yield cfg


@pytest.fixture
def anyio_backend():
    return "asyncio"


@pytest.fixture
async def case(migrated):
    db = Store(migrated.test_database_url, migrated.encryption_key)
    key = SecretStr(uuid4().hex)
    tenant = await db.tenant(key)
    event = NDR(awb="A", ndr_id="N1", reason_code="CUSTOMER_REFUSED", brand="Example",
                payment_mode="COD", cod_amount=100, attempt_no=1, attempted_at=now(),
                address=dict(line1="fixture", city="mock", pincode="123456"), items=[],
                customer=dict(name="synthetic", phone="0000000000", preferred_language=None),
                courier_remark="synthetic")
    try:
        yield db, tenant, event
    finally:
        await db.engine.dispose()


def test_ready(migrated):
    with TestClient(app) as client:
        assert client.get("/ready").status_code == 200
        app.state.db = None
        assert client.get("/ready").status_code == 503
        assert client.get("/health").status_code == 200


@pytest.mark.anyio
async def test_ingestion(case, caplog):
    db, tenant, event = case
    ids = await asyncio.gather(*(ingest(db, tenant, event) for _ in range(4)))
    cid, = filter(None, ids)
    async with db.sessions.begin() as s:
        await s.execute(update(Conversation).where(Conversation.tenant_id == tenant).values(owner="human"))
    assert await ingest(db, tenant, event) is None
    assert await ingest(db, tenant, event.model_copy(update={"ndr_id": "N2"}))
    key = await db.credential(tenant)
    assert await db.tenant(key) == tenant
    other = await db.tenant(SecretStr(uuid4().hex))
    assert await ingest(db, other, event)
    async with db.sessions() as s:
        assert await s.scalar(select(Conversation.owner).filter_by(tenant_id=tenant, id=cid)) == "human"
        assert len((await s.scalars(select(Event).filter_by(tenant_id=tenant))).all()) == 2
        ship = (await s.scalars(select(Shipment).filter_by(tenant_id=tenant))).one()
        assert ship.status is None and b"synthetic" not in ship.customer
        assert ship.identity_hash == db.phone("+91 00000 00000")
        row = await s.get(Tenant, tenant)
        assert key.get_secret_value().encode() not in row.credential
    with pytest.raises(IntegrityError):
        await jobs.enqueue(db, other, cid, "test", now(), "cross")
    assert "synthetic" not in caplog.text and key.get_secret_value() not in caplog.text


async def authorized(db, tenant, event):
    cid = await ingest(db, tenant, event)
    proposal = actions.Proposal(kind="rto", body=Return(reason="synthetic"))
    stale = await actions.stage(db, tenant, cid, proposal)
    version = await actions.stage(db, tenant, cid, proposal)
    with pytest.raises(ValueError):
        await actions.authorize(db, tenant, cid, stale)
    ids = await asyncio.gather(*(actions.authorize(db, tenant, cid, version) for _ in range(2)))
    assert ids[0] == ids[1]
    return ids[0]


@pytest.mark.anyio
async def test_restart(case, migrated):
    db, tenant, event = case
    aid = await authorized(*case)
    tms = AsyncMock()
    calls = []

    async def send(key, awb, body, idem):
        async with db.sessions() as s:
            row = (await s.scalars(select(Action).filter_by(tenant_id=tenant, id=aid))).one()
            assert row.status == "IN_PROGRESS" and str(row.idem) == idem
        calls.append((idem, body))
        if len(calls) == 1:
            raise Transient(429)
        return WriteResult(awb=awb, status="RTO_CONFIRMED", address=event.address,
                           next_attempt=None, payment_mode="COD", opted_out=False, payment_link=None)

    tms.rto.side_effect = send
    first = await actions.execute(db, tms, tenant, aid)
    assert first.status == "RETRY_SCHEDULED"
    with pytest.raises(DBAPIError):
        async with db.sessions.begin() as s:
            await s.execute(update(Action).where(Action.tenant_id == tenant).values(payload=b"changed"))
    fresh = Store(migrated.test_database_url, migrated.encryption_key)
    try:
        result = await actions.execute(fresh, tms, tenant, aid, clock=lambda: first.due)
        assert result.status == "SUCCEEDED" and calls[0] == calls[1]
    finally:
        await fresh.engine.dispose()


@pytest.mark.anyio
@pytest.mark.parametrize("error,status", [(Permanent(422), "FAILED"), (UncertainWrite(), "UNKNOWN_RESULT")])
async def test_failure(case, error, status):
    db, tenant, event = case
    aid = await authorized(*case)
    tms = AsyncMock()
    tms.rto.side_effect = error
    for _ in range(2):
        assert (await actions.execute(db, tms, tenant, aid)).status == status
    assert tms.rto.await_count == 1


@pytest.mark.anyio
async def test_abandoned(case):
    db, tenant, event = case
    aid = await authorized(*case)
    async with db.sessions.begin() as s:
        await s.execute(update(Action).where(Action.tenant_id == tenant).values(
            status="IN_PROGRESS", lease_until=now() - timedelta(minutes=1)))
    assert (await actions.execute(db, None, tenant, aid)).status == "UNKNOWN_RESULT"


@pytest.mark.anyio
async def test_jobs(case):
    db, tenant, event = case
    cid = await ingest(*case)
    args = db, tenant, cid, "reminder", now(), "once"
    jid = await jobs.enqueue(*args)
    assert jid == await jobs.enqueue(*args)
    claims = await asyncio.gather(*(jobs.claim(db, tenant) for _ in range(3)))
    first, = filter(None, claims)
    second = await jobs.claim(db, tenant, now() + timedelta(minutes=3))
    assert not await jobs.finish(db, tenant, first)
    assert await jobs.finish(db, tenant, second, retry_at=now())
    assert await jobs.cancel(db, tenant, jid)
    assert not await jobs.claim(db, tenant)


@pytest.mark.anyio
async def test_suppression(case):
    db, tenant, event = case
    cid = await ingest(*case)
    version = await actions.stage(db, tenant, cid, actions.Proposal(kind="opt_out"))
    await actions.authorize(db, tenant, cid, version)
    assert not await ingest(db, tenant, event.model_copy(update={"awb": "B", "ndr_id": "N2"}))


@pytest.mark.anyio
async def test_poll_resume(case):
    db, tenant, event = case
    gate = asyncio.Event()
    started = asyncio.Event()

    async def stream(key, status, page_delay):
        yield event
        started.set()
        await gate.wait()
        raise Transient()

    tms = AsyncMock()
    tms.events = stream
    poller = Poller(db, tms)
    run = asyncio.create_task(poller.scan(tenant))
    await asyncio.wait_for(started.wait(), 5)
    assert not await poller.scan(tenant)
    gate.set()
    with pytest.raises(Transient):
        await run
    assert not await ingest(*case)
    assert not poller.running


@pytest.mark.anyio
async def test_job_success_and_message(case):
    from backend.db.models import Message

    db, tenant, event = case
    cid = await ingest(*case)
    mid = await db.message(tenant, cid, "customer", "private example")
    async with db.sessions() as s:
        body = await s.scalar(select(Message.content).filter_by(tenant_id=tenant, id=mid))
        assert b"private example" not in body and db.open(body) == "private example"
    jid = await jobs.enqueue(db, tenant, cid, "review", now(), "review")
    job = await jobs.claim(db, tenant)
    assert await jobs.finish(db, tenant, job) == jid
    assert not await jobs.claim(db, tenant)


@pytest.mark.anyio
async def test_concurrent_dispatch_and_recovery(case):
    db, tenant, event = case
    aid = await authorized(*case)
    tms = AsyncMock()
    entered = asyncio.Event()
    release = asyncio.Event()

    async def lost(*args, **kwargs):
        entered.set()
        await release.wait()
        raise UncertainWrite()

    tms.rto.side_effect = lost
    first = asyncio.create_task(actions.resume_due(db, tms, tenant))
    await asyncio.wait_for(entered.wait(), 5)
    assert (await actions.execute(db, tms, tenant, aid)).status == "IN_PROGRESS"
    release.set()
    assert (await first)[0].status == "UNKNOWN_RESULT"
    assert await actions.resume_due(db, tms, tenant) == []
    assert tms.rto.await_count == 1
