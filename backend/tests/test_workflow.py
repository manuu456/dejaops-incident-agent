def post(client, path, *, expected=200, **kwargs):
    response = client.post(path, **kwargs)
    assert response.status_code == expected, response.text
    return response.json()


def test_memory_off_is_generic_and_bounded(operator):
    result = post(operator, "/incidents/INC-3001/diagnose?memory=false")
    assert result["memory"]["source"] == "disabled"
    assert result["recommendation"]["status"] == "limited_evidence"
    assert result["tool_calls_used"] <= 6


def test_queue_is_paginated_and_summary_counts_all_incidents(operator):
    summary = operator.get("/incidents/summary").json()
    assert summary == {"open": 2, "investigating": 0, "resolved": 2, "total": 4}
    first = operator.get("/incidents?limit=2").json()
    second = operator.get("/incidents?limit=2&offset=2").json()
    assert len(first) == len(second) == 2
    assert {row["id"] for row in first}.isdisjoint(row["id"] for row in second)
    assert len(operator.get("/incidents?status=resolved").json()) == 2
    assert len(operator.get("/incidents?q=lookalike").json()) == 1
    assert operator.get("/incidents?limit=101").status_code == 422


def test_similar_incident_recalled_and_checked_before_fix(operator):
    result = post(operator, "/incidents/INC-3001/diagnose?memory=true")
    assert "INC-2812" in result["recommendation"]["evidence"]
    assert result["check"]["name"] == "pool_usage"
    assert result["check"]["source"] == "simulation"
    assert "50/50" in result["check"]["result"]
    assert result["recommendation"]["status"] == "supported"
    assert result["triage"] is None
    assert result["recommendation"]["memory_reverified"] is True
    assert result["tool_calls_used"] <= 6


def test_lookalike_rejects_old_fix_and_checks_redis(operator):
    result = post(operator, "/incidents/INC-3002/diagnose?memory=true")
    assert any(step["step"] == "revise" for step in result["steps"])
    assert result["recommendation"]["cause"] == "redis_memory_pressure"
    assert result["check"]["name"] == "redis_memory_usage"
    assert result["tool_calls_used"] <= 6


def test_demo_seed_cannot_supply_evidence_outside_demo_mode(operator, monkeypatch):
    from backend.app.config import get_settings

    monkeypatch.setattr(get_settings(), "demo_mode", False)
    result = post(operator, "/incidents/INC-3001/diagnose?memory=true")
    assert result["recommendation"]["needs_approval"] is False
    assert result["recommendation"]["check"]["source"] == "unavailable"


def test_intake_redacts_secrets_and_cannot_manufacture_evidence(operator, database):
    from backend.app.models import Incident

    created = post(operator, "/incidents", json={
        "service": "payment-api",
        "environment": "production",
        "title": "Order latency",
        "symptoms": "Checkout timeout for user@example.com with a reported pool 50/50",
        "logs": "api_key=fixture-secret; caller=10.0.0.8",
    })
    assert "user@example.com" not in created["symptoms"]
    _, sessions = database
    with sessions() as db:
        stored = db.get(Incident, created["id"])
        assert "[REDACTED]" in stored.logs
        assert "fixture-secret" not in stored.logs
        assert "10.0.0.8" not in stored.logs
    diagnosis = post(operator, f"/incidents/{created['display_id']}/diagnose?memory=true")
    assert diagnosis["recommendation"]["needs_approval"] is False
    assert diagnosis["recommendation"]["check"]["source"] == "unavailable"


def test_unavailable_telemetry_yields_persisted_triage_without_approval(operator, monkeypatch):
    from unittest.mock import AsyncMock
    from backend.app import agent
    from backend.app.config import get_settings

    monkeypatch.setattr(get_settings(), "demo_mode", False)
    monkeypatch.setattr(get_settings(), "azure_monitor_enabled", False)
    rank = AsyncMock(return_value=[{"cause": "resource_exhaustion", "confidence": 99}])
    monkeypatch.setattr(agent, "rank_hypotheses", rank)
    created = post(operator, "/incidents", json={
        "service": "checkout-api",
        "title": "Initial checkout degradation",
        "symptoms": "Some payment requests time out. Metrics and traces are still being collected.",
    })
    path = f"/incidents/{created['id']}"

    diagnosis = post(operator, f"{path}/diagnose?memory=true")

    assert diagnosis["check"]["source"] == "unavailable"
    assert diagnosis["recommendation"]["needs_approval"] is False
    triage = diagnosis["triage"]
    rank.assert_awaited_once()
    assert triage["shortlist"][0]["cause"] == "db_pool_exhaustion"
    assert 2 <= len(triage["shortlist"]) <= 4
    assert triage["next_check"]["instructions"]
    assert len(triage["next_check"]["distinguishes"]) >= 2
    assert operator.get(f"{path}/diagnosis").json()["triage"] == triage
    post(operator, f"{path}/decision", expected=409, json={
        "decision": "accepted", "recommendation_id": diagnosis["recommendation_id"],
        "cause": diagnosis["recommendation"]["cause"],
        "recommendation": diagnosis["recommendation"]["action"],
    })


def test_resolution_requires_approval_then_updates_scorecard(operator, database):
    from backend.app.agent import _scorecard

    result = post(operator, "/incidents/INC-3001/diagnose?memory=true")
    recommendation = result["recommendation"]
    payload = {
        "cause": recommendation["cause"],
        "action": recommendation["action"],
        "recommendation_id": result["recommendation_id"],
        "result": "worked",
        "notes": "Confirmed by the on-call engineer",
    }
    post(operator, "/incidents/INC-3001/resolve", expected=409, json=payload)
    post(operator, "/incidents/INC-3001/decision", expected=409, json={
        "decision": "accepted",
        "recommendation": "Unrelated action",
        "cause": payload["cause"],
    })
    decision = {
        "decision": "accepted",
        "recommendation": payload["action"],
        "cause": payload["cause"],
        "recommendation_id": result["recommendation_id"],
    }
    post(operator, "/incidents/INC-3001/decision", json=decision)
    stored = operator.get("/incidents/INC-3001/diagnosis")
    assert stored.status_code == 200, stored.text
    assert stored.json()["decision"] == "accepted"
    resolved = post(operator, "/incidents/INC-3001/resolve", json=payload)
    assert resolved["status"] == "resolved"
    post(operator, "/incidents/INC-3001/resolve", expected=409, json=payload)
    _, sessions = database
    with sessions() as db:
        scorecard = _scorecard(db, "payment-api", recommendation["cause"])
    assert scorecard["worked"] == recommendation["record"]["worked"] + 1


def test_new_run_invalidates_approval(operator):
    result = post(operator, "/incidents/INC-3001/diagnose?memory=true")
    recommendation = result["recommendation"]
    decision = {
        "decision": "accepted",
        "recommendation": recommendation["action"],
        "cause": recommendation["cause"],
        "recommendation_id": result["recommendation_id"],
    }
    post(operator, "/incidents/INC-3001/decision", json=decision)
    post(operator, "/incidents/INC-3001/diagnose?memory=true")
    post(operator, "/incidents/INC-3001/decision", expected=409, json=decision)
    post(operator, "/incidents/INC-3001/resolve", expected=409, json={
        "cause": recommendation["cause"],
        "action": recommendation["action"],
        "result": "worked",
    })


def test_manual_outcome_is_audited_without_training_scorecard(operator, database):
    from backend.app.models import Action, AgentStep
    from sqlalchemy import select
    created = post(operator, "/incidents", json={
        "title": "Manual operational incident",
        "service": "orders-api",
        "symptoms": "Independent investigation required",
    })
    path = f"/incidents/{created['id']}/resolve"
    payload = {"mode": "manual", "cause": "network timeout", "action": "Restored connectivity",
               "result": "worked", "reason": "Operator verified recovery in external telemetry"}
    result = post(operator, path, json=payload)
    assert result["status"] == "resolved"
    assert result["memory_written"] is False
    audit = operator.get(f"/incidents/{created['id']}/activity").json()
    assert audit[0]["actor"] == "operator@example.test"
    assert audit[0]["mode"] == "manual"
    assert audit[0]["result"] == "worked"
    post(operator, path, expected=409, json=payload)
    _, sessions = database
    with sessions() as db:
        assert db.scalar(select(Action).where(Action.incident_id == created["id"])) is None
        assert db.scalar(select(AgentStep).where(AgentStep.incident_id == created["id"],
                                               AgentStep.step == "resolve")) is not None


def test_azure_diagnosis_approval_rechecks_freshness(operator, monkeypatch):
    from unittest.mock import AsyncMock
    from backend.app import telemetry
    from backend.app.config import get_settings
    from test_telemetry import response, settings as telemetry_settings

    cfg = get_settings()
    monkeypatch.setattr(cfg, "demo_mode", False)
    monkeypatch.setattr(cfg, "azure_monitor_enabled", True)
    monkeypatch.setattr(cfg, "azure_monitor_mappings", telemetry_settings().azure_monitor_mappings)
    monkeypatch.setattr(cfg, "llm_provider", "disabled")
    monkeypatch.setattr(telemetry, "_query_metric", AsyncMock(return_value=response()))
    created = post(operator, "/incidents", json={
        "title": "Checkout timeout", "service": "payment-api",
        "environment": "production", "symptoms": "Database pool waits are reported",
    })
    path = f"/incidents/{created['id']}"
    result = post(operator, f"{path}/diagnose?memory=true")
    assert result["check"]["source"] == "azure_monitor"
    assert result["recommendation"]["needs_approval"]
    review = {
        "decision": "accepted", "recommendation_id": result["recommendation_id"],
        "cause": result["recommendation"]["cause"], "recommendation": result["recommendation"]["action"],
    }
    post(operator, f"{path}/decision", json=review)
    # The original observation is two minutes old. Shortening the allowable age
    # invalidates it at the outcome gate without executing any network call.
    monkeypatch.setattr(cfg, "azure_monitor_max_age_minutes", 1)
    post(operator, f"{path}/decision", expected=409, json=review)
    post(operator, f"{path}/resolve", expected=409, json={
        "recommendation_id": result["recommendation_id"], "cause": review["cause"],
        "action": review["recommendation"], "result": "worked",
    })


def test_hindsight_outbox_retries_after_vendor_failure(operator, database, monkeypatch):
    import asyncio
    from datetime import datetime
    from unittest.mock import AsyncMock
    from sqlalchemy import select, update
    from backend.app import telemetry, memory_worker
    from backend.app.config import get_settings
    from backend.app.models import MemoryDelivery
    from test_telemetry import response, settings as telemetry_settings

    cfg = get_settings()
    for name, value in {
        "demo_mode": False, "azure_monitor_enabled": True,
        "azure_monitor_mappings": telemetry_settings().azure_monitor_mappings,
        "llm_provider": "disabled", "hindsight_enabled": True,
        "hindsight_url": "https://example.test", "hindsight_api_key": "fixture",
    }.items():
        monkeypatch.setattr(cfg, name, value)
    monkeypatch.setattr(telemetry, "_query_metric", AsyncMock(return_value=response()))
    monkeypatch.setattr(memory_worker.hindsight, "recall", AsyncMock(return_value=[]))
    deliver = AsyncMock(side_effect=[TimeoutError(), None])
    monkeypatch.setattr(memory_worker.hindsight, "retain", deliver)
    created = post(operator, "/incidents", json={
        "title": "Checkout timeout", "service": "payment-api",
        "environment": "production", "symptoms": "Database pool waits are reported",
    })
    path = f"/incidents/{created['id']}"
    result = post(operator, f"{path}/diagnose?memory=true")
    recommendation = result["recommendation"]
    post(operator, f"{path}/decision", json={
        "decision": "accepted", "recommendation_id": result["recommendation_id"],
        "cause": recommendation["cause"], "recommendation": recommendation["action"],
    })
    resolved = post(operator, f"{path}/resolve", json={
        "recommendation_id": result["recommendation_id"], "cause": recommendation["cause"],
        "action": recommendation["action"], "result": "worked",
    })
    assert "queued" in resolved["memory_message"]
    _, sessions = database
    assert asyncio.run(memory_worker.deliver_batch(sessions)) == (0, 1)
    with sessions.begin() as db:
        row = db.scalar(select(MemoryDelivery))
        assert row.attempts == 1 and row.delivered_at is None
        document_id = row.document_id
        db.execute(update(MemoryDelivery).values(available_at=datetime.utcnow()))
    assert asyncio.run(memory_worker.deliver_batch(sessions)) == (1, 0)
    assert all(call.kwargs["document_id"] == document_id for call in deliver.await_args_list)
    assert asyncio.run(memory_worker.deliver_batch(sessions)) == (0, 0)
