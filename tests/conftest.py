import pytest


@pytest.fixture(autouse=True)
def offline(monkeypatch):
    # Never start the development poller during a TestClient lifespan.
    monkeypatch.setenv("POLLING_ENABLED", "false")
