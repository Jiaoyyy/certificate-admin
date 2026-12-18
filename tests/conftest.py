import pytest
from fastapi.testclient import TestClient


@pytest.fixture
def client(tmp_path, monkeypatch):
    monkeypatch.setenv("DB_PATH", str(tmp_path / "test.sqlite"))
    from backend.main import app

    with TestClient(app, raise_server_exceptions=False) as session:
        yield session
