from __future__ import annotations

import os
import time
import psycopg
import pytest
from fastapi.testclient import TestClient

from app.auth import create_session_token, verify_password, verify_session_token
from app.config import Settings
from app.db import _initialized_urls, init_db
from app.main import create_app


def test_auth_token_roundtrip():
    token = create_session_token("secret123")
    assert verify_session_token(token, "secret123") is True
    assert verify_session_token(token, "wrong") is False
    assert verify_session_token("bad.token", "secret123") is False
    assert verify_password("secret123", "secret123") is True
    assert verify_password("nope", "secret123") is False


def test_auth_gate_blocks_without_cookie():
    settings = Settings(database_url="", app_password="my-passcode", cookie_secure=False)
    app = create_app(settings)
    with TestClient(app) as client:
        assert client.get("/api/health").status_code == 200
        status = client.get("/api/auth/status").json()
        assert status == {"auth_required": True, "authenticated": False}
        assert client.get("/api/projects").status_code == 401
        assert client.get("/api/notes/2026-01-01").status_code == 401

        bad = client.post("/api/auth/login", json={"password": "wrong"})
        assert bad.status_code == 401

        ok = client.post("/api/auth/login", json={"password": "my-passcode"})
        assert ok.status_code == 200
        assert ok.json()["authenticated"] is True
        assert client.get("/api/auth/status").json()["authenticated"] is True

        out = client.post("/api/auth/logout")
        assert out.status_code == 200
        assert client.get("/api/auth/status").json()["authenticated"] is False


@pytest.fixture()
def pg_client():
    dsn = os.getenv("TEST_DATABASE_URL")
    if not dsn:
        pytest.skip("Set TEST_DATABASE_URL to run Postgres integration tests")

    settings = Settings(database_url=dsn, app_password="test-pin", cookie_secure=False)
    _initialized_urls.discard(dsn)

    with psycopg.connect(dsn) as conn:
        with conn.cursor() as cur:
            cur.execute("DROP TABLE IF EXISTS daily_notes CASCADE")
            cur.execute("DROP TABLE IF EXISTS time_entries CASCADE")
            cur.execute("DROP TABLE IF EXISTS projects CASCADE")
        conn.commit()

    init_db(settings)
    app = create_app(settings)
    with TestClient(app) as client:
        client.post("/api/auth/login", json={"password": "test-pin"})
        yield client


def test_postgres_timer_lifecycle(pg_client: TestClient):
    projects = pg_client.get("/api/projects").json()
    assert [p["slug"] for p in projects] == ["prelist", "mercor", "content", "other"]

    started = pg_client.post(
        "/api/timer/start",
        json={"project": "prelist", "description": "Testing Neon flow"},
    )
    assert started.status_code == 200
    assert started.json()["status"] == "running"

    time.sleep(1.1)

    stopped = pg_client.post(
        "/api/timer/stop",
        json={"description": "Finished Neon test"},
    )
    assert stopped.status_code == 200
    done = stopped.json()
    assert done["status"] == "completed"
    assert done["duration_seconds"] >= 1
    assert done["description"] == "Finished Neon test"

    entries = pg_client.get("/api/entries?period=all").json()
    assert len(entries) == 1
    assert entries[0]["id"] == done["id"]

    deleted = pg_client.delete(f"/api/entries/{done['id']}")
    assert deleted.status_code == 204
    assert pg_client.get("/api/entries?period=all").json() == []


def test_postgres_daily_note(pg_client: TestClient):
    empty = pg_client.get("/api/notes/2026-03-04").json()
    assert empty == {"date": "2026-03-04", "content": "", "updated_at": None}

    saved = pg_client.put("/api/notes/2026-03-04", json={"content": "- ship notes\n- review deals"})
    assert saved.status_code == 200
    assert saved.json()["content"] == "- ship notes\n- review deals"

    pg_client.put("/api/notes/2026-03-04", json={"content": "edited"})
    assert pg_client.get("/api/notes/2026-03-04").json()["content"] == "edited"
    assert pg_client.get("/api/notes/2026-03-05").json()["content"] == ""
    assert pg_client.get("/api/notes/not-a-date").status_code == 422

    pg_client.put("/api/notes/2026-03-02", json={"content": "older"})
    pg_client.put("/api/notes/2026-03-03", json={"content": "   "})
    history = pg_client.get("/api/notes", params={"before": "2026-03-05"}).json()
    assert [n["date"] for n in history] == ["2026-03-04", "2026-03-02"]
    assert pg_client.get("/api/notes", params={"before": "2026-03-04"}).json()[0]["content"] == "older"
    ranged = pg_client.get("/api/notes", params={"start": "2026-03-03", "before": "2026-03-05"}).json()
    assert [n["date"] for n in ranged] == ["2026-03-04"]
