import pytest
from fastapi.testclient import TestClient
from pydantic import ValidationError

from backend.config import Settings
from backend.main import app


def test_health():
    with TestClient(app) as client:
        response = client.get("/health")
        assert response.status_code == 200
        assert response.json() == {"status": "ok"}


@pytest.mark.parametrize("limit", [0, 31])
def test_rate_limit(limit):
    with pytest.raises(ValidationError):
        Settings(_env_file=None, tms_rate_limit_per_minute=limit)


def test_escalation_follows_reminder():
    with pytest.raises(ValidationError, match="Escalation must follow"):
        Settings(_env_file=None, reminder_delay_minutes=60, escalation_delay_minutes=60)
