"""Read-only Azure Monitor metric checks using deployment-owned mappings."""

import asyncio
import json
import logging
import math
import re
from datetime import datetime, timedelta, timezone
from typing import Literal

import httpx
from pydantic import BaseModel, ConfigDict, Field, field_validator

logger = logging.getLogger(__name__)


class MetricMapping(BaseModel):
    model_config = ConfigDict(extra="forbid")

    resource_id: str
    metric_namespace: str = Field(min_length=1, max_length=200, pattern=r"^[a-zA-Z0-9_. /-]+$")
    metric_name: str = Field(min_length=1, max_length=200, pattern=r"^[a-zA-Z0-9_. -]+$")
    aggregation: Literal["Average", "Maximum", "Minimum", "Total", "Count"]
    threshold: float = Field(allow_inf_nan=False)
    unit: str = Field(min_length=1, max_length=50)
    direction: Literal["gte", "lte"]

    @field_validator("resource_id")
    @classmethod
    def validate_resource_id(cls, value: str) -> str:
        if not re.fullmatch(
            r"/subscriptions/[0-9a-fA-F-]{36}/resourceGroups/[a-zA-Z0-9_.()-]+"
            r"/providers/[a-zA-Z0-9_.-]+(?:/[a-zA-Z0-9_.()-]+/[a-zA-Z0-9_.()-]+)+",
            value, re.IGNORECASE,
        ) or any(segment in (".", "..") for segment in value.split("/")):
            raise ValueError("Expected an ARM resource ID")
        return value


def unavailable(name: str, reason: str = "Verified telemetry is unavailable") -> dict:
    return {"name": name, "result": reason, "source": "unavailable", "read_only": True}


def azure_evidence_is_current(check: dict, service: str, environment: str, settings) -> bool:
    """Recheck observation freshness and deployment mapping before approval."""
    if not settings.azure_monitor_enabled or settings.demo_mode or check.get("source") != "azure_monitor":
        return False
    try:
        mapping = MetricMapping.model_validate(json.loads(settings.azure_monitor_mappings)[service][environment][check["name"]])
        observed_at = datetime.fromisoformat(check["observed_at"])
        now = datetime.now(timezone.utc)
        value = check["value"]
        return (
            now - timedelta(minutes=settings.azure_monitor_max_age_minutes) <= observed_at <= now
            and check.get("condition_met") is True
            and type(value) in (float, int) and math.isfinite(value)
            and all(check.get(field) == configured for field, configured in mapping.model_dump().items())
            and (value >= mapping.threshold if mapping.direction == "gte" else value <= mapping.threshold)
        )
    except (KeyError, ValueError, TypeError):
        return False


async def _query_metric(mapping: MetricMapping, start: datetime, end: datetime, timeout: int) -> dict:
    from azure.identity.aio import DefaultAzureCredential

    async with DefaultAzureCredential(exclude_interactive_browser_credential=True) as credential:
        token = await credential.get_token("https://management.azure.com/.default")
        async with httpx.AsyncClient(timeout=timeout, follow_redirects=False) as client:
            response = await client.get(
                f"https://management.azure.com{mapping.resource_id}/providers/Microsoft.Insights/metrics",
                params={"api-version": "2023-10-01",
                        "timespan": f"{start.isoformat()}/{end.isoformat()}",
                        "interval": "PT1M", "metricnames": mapping.metric_name,
                        "aggregation": mapping.aggregation, "metricnamespace": mapping.metric_namespace},
                headers={"Authorization": f"Bearer {token.token}"},
            )
            response.raise_for_status()
            return response.json()


def _extract_observation(payload: dict, mapping: MetricMapping, earliest: datetime, latest: datetime) -> tuple[datetime, float]:
    metrics = payload["value"]
    if len(metrics) != 1 or payload.get("namespace", "").casefold() != mapping.metric_namespace.casefold():
        raise ValueError("Unexpected metric response")
    metric = metrics[0]
    expected_id = f"{mapping.resource_id}/providers/Microsoft.Insights/metrics/{mapping.metric_name}"
    if (metric["id"].casefold() != expected_id.casefold()
            or metric["name"]["value"].casefold() != mapping.metric_name.casefold()
            or metric["unit"].casefold() != mapping.unit.casefold()
            or metric.get("errorCode", "Success") != "Success"):
        raise ValueError("Metric identity, unit or status did not match mapping")
    series = metric["timeseries"]
    if len(series) != 1:
        raise ValueError("Ambiguous metric series")
    observations = []
    for point in series[0]["data"]:
        timestamp = datetime.fromisoformat(point["timeStamp"].replace("Z", "+00:00"))
        value = point.get(mapping.aggregation.lower())
        if (earliest <= timestamp <= latest and type(value) in (int, float)
                and math.isfinite(value)):
            observations.append((timestamp, float(value)))
    if not observations:
        raise ValueError("No fresh numeric observations")
    return max(observations, key=lambda point: point[0])


async def read_azure_check(name: str, service: str, environment: str, settings) -> dict:
    if not settings.azure_monitor_enabled or settings.demo_mode:
        return unavailable(name)
    try:
        mappings = json.loads(settings.azure_monitor_mappings)
        raw_mapping = mappings[service][environment][name]
    except (KeyError, ValueError, TypeError):
        return unavailable(name, "No approved Azure Monitor mapping for this service and environment")
    try:
        mapping = MetricMapping.model_validate(raw_mapping)
        end = datetime.now(timezone.utc).replace(second=0, microsecond=0)
        start = end - timedelta(minutes=settings.azure_monitor_max_age_minutes)
        payload = await asyncio.wait_for(
            _query_metric(mapping, start, end, settings.azure_monitor_timeout_seconds),
            timeout=settings.azure_monitor_timeout_seconds,
        )
        observed_at, value = _extract_observation(
            payload, mapping, datetime.now(timezone.utc) - timedelta(minutes=settings.azure_monitor_max_age_minutes),
            end - timedelta(minutes=1),
        )
    except Exception as error:
        logger.warning("Azure Monitor check unavailable (%s)", type(error).__name__)
        return unavailable(name, "Azure Monitor did not provide a fresh, validated observation")

    condition_met = value >= mapping.threshold if mapping.direction == "gte" else value <= mapping.threshold
    return {
        "name": name, "result": f"{mapping.metric_name}: {value:g} {mapping.unit}",
        "source": "azure_monitor", "read_only": True,
        "resource_id": mapping.resource_id, "metric_namespace": mapping.metric_namespace,
        "metric_name": mapping.metric_name, "aggregation": mapping.aggregation,
        "observed_at": observed_at.isoformat(), "checked_at": datetime.now(timezone.utc).isoformat(),
        "value": value, "unit": mapping.unit, "threshold": mapping.threshold,
        "direction": mapping.direction, "condition_met": condition_met,
    }
