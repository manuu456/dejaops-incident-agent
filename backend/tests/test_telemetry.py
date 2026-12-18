import asyncio
import json
from datetime import datetime, timedelta, timezone
from types import SimpleNamespace
from unittest.mock import AsyncMock

import pytest

from backend.app import telemetry


RESOURCE = "/subscriptions/11111111-1111-1111-1111-111111111111/resourceGroups/pilot/providers/Microsoft.Web/sites/payment"
MAPPING = {
    "resource_id": RESOURCE,
    "metric_namespace": "Microsoft.Web/sites",
    "metric_name": "PoolUsagePercent",
    "aggregation": "Average",
    "direction": "gte",
    "threshold": 90,
    "unit": "Percent",
}


def settings(**overrides):
    data = dict(azure_monitor_enabled=True, demo_mode=False,
                azure_monitor_mappings=json.dumps({"payment-api": {"production": {"pool_usage": MAPPING}}}),
                azure_monitor_max_age_minutes=10, azure_monitor_timeout_seconds=8)
    return SimpleNamespace(**(data | overrides))


def response(value=91, age=2, unit="Percent", resource=RESOURCE):
    now = datetime.now(timezone.utc).replace(second=0, microsecond=0)
    return {
        "namespace": MAPPING["metric_namespace"],
        "value": [{
            "id": f"{resource}/providers/Microsoft.Insights/metrics/{MAPPING['metric_name']}",
            "name": {"value": MAPPING["metric_name"]},
            "unit": unit, "errorCode": "Success",
            "timeseries": [{"data": [{"timeStamp": (now - timedelta(minutes=age)).isoformat(),
                                     "average": value}]}],
        }],
    }


def read(cfg=None, environment="production"):
    return asyncio.run(telemetry.read_azure_check("pool_usage", "payment-api", environment, cfg or settings()))


def test_valid_azure_reading_returns_provenance_and_condition(monkeypatch):
    query = AsyncMock(return_value=response())
    monkeypatch.setattr(telemetry, "_query_metric", query)
    result = read()
    assert result["source"] == "azure_monitor"
    assert result["condition_met"] is True
    assert result["resource_id"] == RESOURCE
    assert result["value"] == 91 and result["unit"] == "Percent"
    assert result["observed_at"]
    query.assert_awaited_once()
    assert query.await_args.args[0].resource_id == RESOURCE


def test_no_network_for_disabled_demo_or_unmapped_check(monkeypatch):
    query = AsyncMock()
    monkeypatch.setattr(telemetry, "_query_metric", query)
    assert read(settings(azure_monitor_enabled=False))["source"] == "unavailable"
    assert read(settings(demo_mode=True))["source"] == "unavailable"
    assert read(environment="staging")["source"] == "unavailable"
    query.assert_not_awaited()


@pytest.mark.parametrize("overrides", [
    {"age": 30}, {"age": 0}, {"age": -2},
    {"value": None}, {"value": float("nan")}, {"unit": "Bytes"},
    {"resource": RESOURCE + "other"},
])
def test_invalid_response_fails_closed(monkeypatch, overrides):
    monkeypatch.setattr(telemetry, "_query_metric", AsyncMock(return_value=response(**overrides)))
    result = read()
    assert result["source"] == "unavailable"
    assert "condition_met" not in result


def test_below_threshold_and_network_failure(monkeypatch):
    monkeypatch.setattr(telemetry, "_query_metric", AsyncMock(return_value=response(value=30)))
    assert read()["condition_met"] is False
    monkeypatch.setattr(telemetry, "_query_metric", AsyncMock(side_effect=TimeoutError))
    assert read()["source"] == "unavailable"


def test_approval_evidence_must_stay_fresh_and_mapped(monkeypatch):
    monkeypatch.setattr(telemetry, "_query_metric", AsyncMock(return_value=response()))
    check = read()
    assert telemetry.azure_evidence_is_current(check, "payment-api", "production", settings())
    assert not telemetry.azure_evidence_is_current(check, "payment-api", "staging", settings())
    expired = check | {"observed_at": (datetime.now(timezone.utc) - timedelta(minutes=20)).isoformat()}
    assert not telemetry.azure_evidence_is_current(expired, "payment-api", "production", settings())
    changed = check | {"threshold": 100}
    assert not telemetry.azure_evidence_is_current(changed, "payment-api", "production", settings())


def test_incident_diagnosis_uses_live_contract_not_simulator(operator, monkeypatch):
    from backend.app import agent
    from backend.app.config import get_settings

    cfg = get_settings()
    monkeypatch.setattr(cfg, "demo_mode", False)
    monkeypatch.setattr(cfg, "azure_monitor_enabled", True)
    monkeypatch.setattr(cfg, "azure_monitor_mappings", settings().azure_monitor_mappings)
    monkeypatch.setattr(cfg, "llm_provider", "disabled")
    monkeypatch.setattr(agent, "rank_hypotheses", AsyncMock(return_value=None))
    monkeypatch.setattr(telemetry, "_query_metric", AsyncMock(return_value=response()))

    incident = operator.post("/incidents", json={
        "title": "Payment request timeout", "service": "payment-api", "environment": "production",
        "symptoms": "Timeout occurred", "logs": "Unverified text",
    }).json()
    result = operator.post(f"/incidents/{incident['id']}/diagnose?memory=true")
    assert result.status_code == 200, result.text
    body = result.json()
    assert body["check"]["source"] == "azure_monitor"
    assert body["recommendation"]["needs_approval"] is True
    assert "runbook" in body["recommendation"]["action"]
