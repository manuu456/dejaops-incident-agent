import os
from collections import Counter, deque
from unittest.mock import patch

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import create_engine
from sqlalchemy.orm import sessionmaker

ORIGIN = "http://localhost:5173"
PASSWORD = "Test-only long passphrase"


@pytest.fixture
def database(tmp_path):
    engine = create_engine(
        f"sqlite:///{(tmp_path / 'dejaops.db').as_posix()}",
        connect_args={"check_same_thread": False},
    )
    try:
        yield engine, sessionmaker(bind=engine, expire_on_commit=False)
    finally:
        engine.dispose()


@pytest.fixture
def client(database, monkeypatch):
    engine, sessions = database
    with patch.dict(os.environ, {
        "DATABASE_URL": str(engine.url),
        "CORS_ORIGINS": ORIGIN,
        "DEMO_MODE": "true",
        "AUTH_COOKIE_SECURE": "false",
        "HINDSIGHT_URL": "",
        "HINDSIGHT_API_KEY": "",
        "GROQ_API_KEY": "",
        "LLM_PROVIDER": "disabled",
    }):
        from backend.app import auth, main

    # Test collection may import application modules before the environment
    # patch above. Override the shared cached settings for this fixture too.
    for name, value in {
        "demo_mode": True,
        "schema_auto_create": True,
        "auth_provider": "local",
        "auth_cookie_secure": False,
        "cors_origins": ORIGIN,
        "hindsight_enabled": False,
        "azure_monitor_enabled": False,
        "llm_provider": "disabled",
    }.items():
        monkeypatch.setattr(main.settings, name, value)

    def get_test_db():
        with sessions() as db:
            yield db

    monkeypatch.setattr(main, "engine", engine)
    monkeypatch.setattr(main, "SessionLocal", sessions)
    monkeypatch.setattr(auth, "_LOGIN_ATTEMPTS", deque())
    monkeypatch.setattr(auth, "_ATTEMPTS_BY_IP", Counter())
    monkeypatch.setitem(main.app.dependency_overrides, main.get_db, get_test_db)
    with TestClient(main.app, base_url=ORIGIN, headers={"Origin": ORIGIN}) as test_client:
        yield test_client


@pytest.fixture
def login(client, database):
    from backend.app.auth import create_user

    _, sessions = database

    def authenticate(role="operator"):
        with sessions() as db:
            create_user(db, f"{role}@example.test", PASSWORD, role)
            db.commit()
        response = client.post("/auth/login", json={
            "email": f"{role}@example.test",
            "password": PASSWORD,
        })
        assert response.status_code == 200, response.text
        assert response.json()["role"] == role
        return response
    return authenticate


@pytest.fixture
def operator(client, login):
    login()
    return client
