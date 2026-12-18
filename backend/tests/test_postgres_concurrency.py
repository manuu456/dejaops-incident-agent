"""Opt-in integration test against the CI PostgreSQL database."""
from collections import Counter, deque
from concurrent.futures import ThreadPoolExecutor
import os
from threading import Barrier
from uuid import uuid4

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import create_engine, func, select
from sqlalchemy.engine import make_url
from sqlalchemy.orm import sessionmaker


@pytest.mark.skipif(not os.environ.get("DEJAOPS_TEST_POSTGRES_URL"), reason="Requires disposable local PostgreSQL CI database")
def test_concurrent_postgres_resolution_is_written_once(monkeypatch):
    url = make_url(os.environ["DEJAOPS_TEST_POSTGRES_URL"])
    if url.get_backend_name() != "postgresql" or url.host not in {"localhost", "127.0.0.1"} or url.database != "dejaops_test":
        pytest.fail("Concurrency test requires the disposable loopback dejaops_test database")
    from backend.app import auth, main
    from backend.app.config import get_settings
    from backend.app.models import Action, AgentStep, Incident

    engine = create_engine(url, pool_pre_ping=True)
    sessions = sessionmaker(bind=engine, expire_on_commit=False)

    def get_test_db():
        with sessions() as db:
            yield db

    settings = get_settings()
    origin = "http://localhost:5173"
    for name, value in {
        "demo_mode": True, "schema_auto_create": False, "auth_provider": "local",
        "auth_cookie_secure": False, "cors_origins": origin, "hindsight_enabled": False,
        "azure_monitor_enabled": False, "llm_provider": "disabled",
    }.items():
        monkeypatch.setattr(settings, name, value)
    monkeypatch.setattr(main, "engine", engine)
    monkeypatch.setattr(main, "SessionLocal", sessions)
    monkeypatch.setattr(auth, "_LOGIN_ATTEMPTS", deque())
    monkeypatch.setattr(auth, "_ATTEMPTS_BY_IP", Counter())
    monkeypatch.setitem(main.app.dependency_overrides, main.get_db, get_test_db)

    email = f"concurrency-{uuid4().hex}@example.test"
    password = "Test-only long passphrase"
    try:
        with TestClient(main.app, base_url=origin, headers={"Origin": origin}) as client:
            assert client.get("/ready").status_code == 200
            with sessions.begin() as db:
                auth.create_user(db, email, password, "operator")
            assert client.post("/auth/login", json={"email": email, "password": password}).status_code == 200
            diagnosis = client.post("/incidents/INC-3001/diagnose?memory=true")
            assert diagnosis.status_code == 200, diagnosis.text
            result = diagnosis.json()
            recommendation = result["recommendation"]
            approval = client.post("/incidents/INC-3001/decision", json={
                "decision": "accepted", "recommendation_id": result["recommendation_id"],
                "cause": recommendation["cause"], "recommendation": recommendation["action"],
            })
            assert approval.status_code == 200, approval.text
            cookies = dict(client.cookies)
        barrier = Barrier(2, timeout=10)
        payload = {
            "recommendation_id": result["recommendation_id"],
            "cause": recommendation["cause"], "action": recommendation["action"], "result": "worked",
        }

        def submit():
            # Separate clients create separate event-loop portals and DB sessions.
            # Synchronize before the request to exercise competing transactions.
            contender = TestClient(main.app, base_url=origin, cookies=cookies, headers={"Origin": origin})
            barrier.wait()
            return contender.post("/incidents/INC-3001/resolve", json=payload).status_code

        with ThreadPoolExecutor(max_workers=2) as pool:
            replies = [pool.submit(submit) for _ in range(2)]
            assert sorted(reply.result(timeout=30) for reply in replies) == [200, 409]
        with sessions() as db:
            incident_id = db.scalar(select(Incident.id).where(Incident.display_id == "INC-3001"))
            assert db.scalar(select(func.count(Action.id)).where(Action.incident_id == incident_id)) == 1
            assert db.scalar(select(func.count(AgentStep.id)).where(
                AgentStep.incident_id == incident_id, AgentStep.step == "resolve"
            )) == 1
    finally:
        engine.dispose()
