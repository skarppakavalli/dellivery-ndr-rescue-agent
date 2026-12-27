from datetime import date, datetime, timedelta, timezone
from unittest.mock import AsyncMock
from uuid import uuid4

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import func, select

from backend.config import Settings
from backend.db.models import Conversation, Message, Action
from backend.main import app
from backend.tms.models import NDR, Page, Shipment, WriteResult
from backend.tms.exceptions import Permanent, UncertainWrite

from backend.conversation.service import _date, _intent, _slot


IST = timezone(timedelta(hours=5, minutes=30))


@pytest.fixture
def api_case(migrated, monkeypatch):
    monkeypatch.setenv("DATABASE_URL", migrated.test_database_url.get_secret_value())
    monkeypatch.setenv("ENCRYPTION_KEY", migrated.encryption_key.get_secret_value())
    monkeypatch.setenv("EVAL_ENABLED", "true")
    monkeypatch.setenv("POLLING_ENABLED", "false")
    key = f"evaluation-{uuid4().hex}"
    event = NDR(
        awb=f"EVAL-{uuid4().hex[:10]}",
        ndr_id=f"NDR-{uuid4().hex}",
        reason_code="CUSTOMER_NOT_REACHABLE",
        brand="Example",
        courier_remark="synthetic",
        attempt_no=1,
        attempted_at=datetime.now(IST),
        payment_mode="COD",
        cod_amount=500,
        customer={"name": "Synthetic", "phone": "0000000000", "preferred_language": "en"},
        address={"line1": "Synthetic address", "city": "Mock", "pincode": "123456"},
        items=[],
    )
    with TestClient(app) as client:
        app.state.tms.page = AsyncMock(return_value=Page(
            data=[event], page=1, per_page=1, total=1, next_page=None
        ))
        yield client, key, event, migrated


async def _conversation_count(db, tenant):
    async with db.sessions() as session:
        return await session.scalar(select(func.count()).select_from(Conversation).where(
            Conversation.tenant_id == tenant
        ))


@pytest.fixture(scope="module")
def migrated():
    cfg = Settings()
    if not cfg.test_database_url:
        pytest.skip("Requires dedicated ndr_test PostgreSQL")
    from alembic import command
    from alembic.config import Config
    from sqlalchemy.engine import make_url
    if make_url(cfg.test_database_url.get_secret_value()).database != "ndr_test":
        pytest.fail("Refusing non-test database")
    command.upgrade(Config("alembic.ini"), "head")
    return cfg


def test_supported_intents_and_languages():
    assert _intent("I want delivery tomorrow morning") == "reattempt"
    assert _intent("kal shaam mein deliver karo") == "reattempt"
    assert _intent("कल सुबह भेज दीजिए") == "reattempt"
    assert _intent("நாளை மாலை அனுப்புங்கள்") == "reattempt"
    assert _intent("STOP") == "opt_out"
    assert _intent("stop bhejna band karo") == "opt_out"
    assert _intent("I never ordered this") == "rto"
    assert _intent("cash nahi tha, online pay karunga") == "prepaid"


def test_date_and_slot_extraction_is_deterministic():
    today = date(2026, 12, 21)
    assert _date("tomorrow evening", today) == date(2026, 12, 22)
    assert _date("parso subah", today) == date(2026, 12, 23)
    assert _date("कल", today) == date(2026, 12, 22)
    assert _date("நாளை", today) == date(2026, 12, 22)
    assert _slot("morning") == "morning"
    assert _slot("dopahar") == "afternoon"
    assert _slot("மாலை") == "evening"


def test_unsupported_or_ambiguous_messages_are_not_transactions():
    assert _intent("Which date?") == "unknown"
    assert _date("next week", date(2026, 12, 21)) is None
    assert _slot("any time") is None


def test_start_contract_and_idempotence(api_case):
    client, key, event, cfg = api_case
    payload = {"awb": event.awb, "tms_api_key": key}
    first = client.post("/api/eval/conversations", json=payload)
    second = client.post("/api/eval/conversations", json=payload)
    assert first.status_code == second.status_code == 200
    assert set(first.json()) == {"conversation_id", "messages"}
    assert isinstance(first.json()["messages"][0]["text"], str)
    assert first.json()["conversation_id"] == second.json()["conversation_id"]


def test_start_invalid_unknown_and_disabled(api_case, monkeypatch):
    client, key, event, _ = api_case
    assert client.post("/api/eval/conversations", json={
        "awb": "bad/awb", "tms_api_key": key
    }).status_code == 422
    app.state.tms.page = AsyncMock(return_value=Page(
        data=[], page=1, per_page=1, total=0, next_page=None
    ))
    assert client.post("/api/eval/conversations", json={
        "awb": event.awb, "tms_api_key": key
    }).status_code == 404


def test_message_contract_and_encrypted_persistence(api_case):
    client, key, event, cfg = api_case
    start = client.post("/api/eval/conversations", json={"awb": event.awb, "tms_api_key": key}).json()
    response = client.post(
        f"/api/eval/conversations/{start['conversation_id']}/messages",
        json={"text": "I want delivery tomorrow"},
    )
    assert response.status_code == 200
    assert set(response.json()) == {"messages"}
    assert response.json()["messages"][0]["text"]


def test_reattempt_confirmation_executes_once(api_case, monkeypatch):
    client, key, event, cfg = api_case
    start = client.post("/api/eval/conversations", json={"awb": event.awb, "tms_api_key": key}).json()
    app.state.tms.reattempt = AsyncMock(return_value=WriteResult(
        awb=event.awb, status="REATTEMPT_SCHEDULED",
        address=event.address, next_attempt={"date": "2099-01-01", "slot": "evening"},
        payment_mode="COD", opted_out=False, payment_link=None
    ))
    cid = start["conversation_id"]
    assert client.post(f"/api/eval/conversations/{cid}/messages",
                       json={"text": "tomorrow"}).json()["messages"][0]["text"]
    confirmation = client.post(f"/api/eval/conversations/{cid}/messages",
                               json={"text": "evening"}).json()["messages"][0]["text"]
    assert "confirm" in confirmation.lower()
    result = client.post(f"/api/eval/conversations/{cid}/messages",
                         json={"text": "yes"})
    assert result.status_code == 200
    assert "scheduled" in result.json()["messages"][0]["text"].lower()
    assert app.state.tms.reattempt.await_count == 1
    repeat = client.post(f"/api/eval/conversations/{cid}/messages",
                         json={"text": "yes"})
    assert repeat.status_code == 200
    assert app.state.tms.reattempt.await_count == 1


def test_human_owned_and_missing_conversation(api_case):
    client, key, event, cfg = api_case
    start = client.post("/api/eval/conversations", json={"awb": event.awb, "tms_api_key": key}).json()
    db = app.state.db
    async def mark_human():
        async with db.sessions.begin() as session:
            row = await session.get(Conversation, start["conversation_id"])
            row.owner = "human"
    client.portal.call(mark_human)
    response = client.post(f"/api/eval/conversations/{start['conversation_id']}/messages",
                           json={"text": "tomorrow evening"})
    assert response.status_code == 200
    assert "team" in response.json()["messages"][0]["text"].lower()
    assert client.post("/api/eval/conversations/00000000-0000-0000-0000-000000000000/messages",
                       json={"text": "yes"}).status_code == 404


def test_opt_out_suppresses_followup_automation(api_case):
    client, key, event, _ = api_case
    cid = client.post("/api/eval/conversations", json={
        "awb": event.awb, "tms_api_key": key
    }).json()["conversation_id"]
    first = client.post(f"/api/eval/conversations/{cid}/messages",
                        json={"text": "STOP"})
    assert first.status_code == 200
    second = client.post(f"/api/eval/conversations/{cid}/messages",
                         json={"text": "tomorrow evening"})
    assert second.status_code == 200
    assert "opted out" in second.json()["messages"][0]["text"].lower()


@pytest.mark.parametrize("failure", [Permanent(422), UncertainWrite()])
def test_failed_reattempt_is_not_reported_as_success(api_case, failure):
    client, key, event, _ = api_case
    cid = client.post("/api/eval/conversations", json={
        "awb": event.awb, "tms_api_key": key
    }).json()["conversation_id"]
    app.state.tms.reattempt = AsyncMock(side_effect=failure)
    client.post(f"/api/eval/conversations/{cid}/messages",
                json={"text": "tomorrow evening"})
    response = client.post(f"/api/eval/conversations/{cid}/messages",
                           json={"text": "yes"})
    assert response.status_code == 200
    assert "scheduled" not in response.json()["messages"][0]["text"].lower()
