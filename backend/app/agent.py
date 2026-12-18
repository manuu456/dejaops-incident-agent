import json
from dataclasses import dataclass
from datetime import datetime

from sqlalchemy import func, select
from sqlalchemy.orm import Session

from .config import get_settings
from .hindsight import hindsight
from .llm import rank_hypotheses
from .models import Action, AgentStep, Change, Check, Incident, IncidentStatus
from .telemetry import read_azure_check, unavailable
from .triage import build_triage


MAX_TOOL_CALLS = 6


@dataclass
class DiagnosisResult:
    memories: list[dict]
    hypotheses: list[dict]
    check: dict
    recommendation: dict
    steps: list[dict]
    memory: dict
    tool_calls_used: int
    triage: dict | None = None


def _scorecard(db: Session, service: str, cause: str) -> dict:
    rows = db.execute(
        select(Action.result, func.count(Action.id))
        .join(Incident)
        .where(Incident.service == service, Action.cause == cause)
        .group_by(Action.result)
    ).all()
    counts = {result: count for result, count in rows}
    return {"worked": counts.get("worked", 0), "failed": counts.get("failed", 0)}


def _local_memories(db: Session, incident: Incident) -> list[dict]:
    rows = db.execute(
        select(Incident)
        .where(
            Incident.id != incident.id,
            Incident.service == incident.service,
            Incident.status == IncidentStatus.RESOLVED,
        )
        .order_by(Incident.created_at.desc())
        .limit(5)
    ).scalars().all()
    memories = []
    for row in rows:
        attempts = "; ".join(f"{item.action} ({item.result})" for item in row.actions)
        memories.append({
            "id": row.display_id,
            "content": f"{row.title}: cause={row.cause}; attempts={attempts or 'not recorded'}",
            "source": "local_facts",
            "type": "experience",
            "created_at": row.created_at.isoformat() if row.created_at else None,
        })
    return memories


def _rank_known_causes(service: str, evidence: str) -> list[dict] | None:
    text = f"{service} {evidence}".lower()
    if "payment" in text or "checkout" in text or "timeout" in text:
        return [
            {"cause": "db_pool_exhaustion", "confidence": 82},
            {"cause": "redis_memory_pressure", "confidence": 43},
            {"cause": "worker_saturation", "confidence": 31},
        ]
    if "redis" in text or "cache" in text or "evict" in text:
        return [
            {"cause": "redis_memory_pressure", "confidence": 88},
            {"cause": "db_pool_exhaustion", "confidence": 46},
            {"cause": "origin_database_saturation", "confidence": 30},
        ]
    return None


_DEMO_READINGS = {
    ("INC-3001", "Checkout latency and timeout spike", "pool_usage"): "50/50 active; acquire waiters=37",
    ("INC-3002", "Lookalike payment timeout", "pool_usage"): "18/50 active; pool has capacity",
    ("INC-3002", "Lookalike payment timeout", "redis_memory_usage"): "memory=96%; evictions=1,204/min",
}

DEFAULT_HYPOTHESES = (
    {"cause": "service_dependency_failure", "confidence": 55},
    {"cause": "resource_exhaustion", "confidence": 38},
    {"cause": "configuration_error", "confidence": 30},
)


def fallback_hypotheses(service: str, evidence: str) -> list[dict]:
    return _rank_known_causes(service, evidence) or [dict(item) for item in DEFAULT_HYPOTHESES]


async def _read_check(name: str, incident: Incident, settings) -> dict:
    reading = None
    if settings.demo_mode and incident.service == "payment-api":
        reading = _DEMO_READINGS.get((incident.display_id, incident.title, name))
    if not reading:
        if settings.demo_mode:
            return unavailable(name)
        return await read_azure_check(name, incident.service, incident.environment, settings)
    return {
        "name": name,
        "result": reading,
        "source": "simulation",
        "read_only": True,
        "condition_met": "50/50" in reading or "96%" in reading,
    }


def _action_history(db: Session, service: str, cause: str) -> tuple[str | None, list[str]]:
    rows = db.execute(
        select(Action)
        .join(Incident)
        .where(Incident.service == service, Action.cause == cause)
        .order_by(Action.id.desc())
    ).scalars().all()
    worked = next((row.action for row in rows if row.result == "worked"), None)
    failed = list(dict.fromkeys(row.action for row in rows if row.result == "failed"))
    return worked, failed


def _step(name: str, tool: str, input_data: dict, output: dict) -> dict:
    return {"step": name, "tool": tool, "input": input_data, "output": output}


async def diagnose(db: Session, incident: Incident, memory_enabled: bool) -> DiagnosisResult:
    steps: list[dict] = []
    tool_calls = 0
    settings = get_settings()
    evidence_text = f"{incident.service} {incident.title} {incident.symptoms} {incident.logs}"

    memories: list[dict] = []
    memory_state = {"enabled": memory_enabled, "source": "disabled", "available": False, "message": "Memory is off"}
    if memory_enabled:
        tool_calls += 1
        remote_error = False
        try:
            if not settings.demo_mode:
                memories = await hindsight.recall(incident.service, incident.symptoms)
        except Exception:
            remote_error = True
            memories = []
        if memories:
            memory_state = {"enabled": True, "source": "hindsight", "available": True, "message": "Hindsight recall active"}
        else:
            memories = _local_memories(db, incident)
            configured = bool(settings.hindsight_enabled and settings.hindsight_url and settings.hindsight_api_key)
            message = "Hindsight unavailable; using raw incident facts" if remote_error else (
                "No Hindsight match; using raw incident facts" if configured else (
                    "Local demo memory" if settings.demo_mode else "Local incident memory"
                )
            )
            memory_state = {"enabled": True, "source": "local_facts", "available": bool(memories), "message": message}
        steps.append(_step("remember", "recall_incidents", {"service": incident.service}, {"count": len(memories), "source": memory_state["source"]}))

    known = None
    baseline = fallback_hypotheses(incident.service, evidence_text)
    model_source = "deterministic"
    if not settings.demo_mode:
        known = await rank_hypotheses(incident.service, incident.symptoms, incident.logs)
        if known:
            model_source = settings.llm_provider
    if not known:
        known = baseline
        if baseline == list(DEFAULT_HYPOTHESES):
            model_source = "saved_fallback"
    hypotheses = [dict(item) for item in known[:3]]
    steps.append(_step("hypothesize", "rank_causes", {"limit": 3}, {"causes": [h["cause"] for h in hypotheses], "source": model_source}))

    first_cause = hypotheses[0]["cause"]
    first_check_name = "redis_memory_usage" if first_cause == "redis_memory_pressure" else (
        "pool_usage" if first_cause == "db_pool_exhaustion" else "service_health"
    )
    tool_calls += 1
    check = await _read_check(first_check_name, incident, settings)
    db.add(Check(incident_id=incident.id, name=check["name"], result=check["result"]))
    steps.append(_step("test", "run_check", {"name": check["name"]}, check))

    supported = False
    if check["name"] in ("pool_usage", "redis_memory_usage") and check.get("condition_met") is True:
        supported = True
    elif check["name"] == "pool_usage" and check.get("condition_met") is False:
        hypotheses = [
            {"cause": "redis_memory_pressure", "confidence": 79},
            {"cause": "worker_saturation", "confidence": 34},
            {"cause": "db_pool_exhaustion", "confidence": 8, "status": "rejected" if settings.demo_mode else "threshold_not_met"},
        ]
        steps.append(_step("revise", "reject_hypothesis" if settings.demo_mode else "check_alternative", {"cause": "db_pool_exhaustion"}, {"reason": check["result"]}))
        if tool_calls < MAX_TOOL_CALLS:
            tool_calls += 1
            check = await _read_check("redis_memory_usage", incident, settings)
            db.add(Check(incident_id=incident.id, name=check["name"], result=check["result"]))
            steps.append(_step("test", "run_check", {"name": check["name"]}, check))
            supported = check.get("condition_met") is True

    cause = hypotheses[0]["cause"]
    hypotheses[0]["status"] = "supported" if supported else "not_enough_evidence"
    scorecard = {"worked": 0, "failed": 0}
    worked_action = None
    failed_actions: list[str] = []
    if memory_enabled and supported and tool_calls < MAX_TOOL_CALLS:
        tool_calls += 1
        scorecard = _scorecard(db, incident.service, cause)
        worked_action, failed_actions = _action_history(db, incident.service, cause)

    recent_changes: list[Change] = []
    if tool_calls < MAX_TOOL_CALLS:
        tool_calls += 1
        recent_changes = db.execute(
            select(Change).where(Change.service == incident.service).order_by(Change.created_at.desc()).limit(3)
        ).scalars().all()

    memory_dates = []
    for memory in memories:
        raw_date = memory.get("created_at")
        if raw_date:
            try:
                memory_dates.append(datetime.fromisoformat(raw_date))
            except ValueError:
                pass
    requires_reverification = bool(
        memory_enabled and memory_dates and any(
            change.created_at and change.created_at.replace(tzinfo=None) > min(date.replace(tzinfo=None) for date in memory_dates)
            for change in recent_changes
        )
    )

    triage = None
    if not supported:
        triage = build_triage([], baseline, incident.symptoms)
        status = "not_enough_evidence"
        action = "Collect the suggested observations before confirming a cause"
    elif not memory_enabled:
        status = "limited_evidence"
        action = "Validate the observed saturation and review the service runbook before changing production"
    else:
        status = "supported"
        action = (worked_action if settings.demo_mode else None) or (
            "Increase database pool size with a staged rollout" if cause == "db_pool_exhaustion"
            else "Scale Redis memory and warm the highest-traffic keys"
        )
        if not settings.demo_mode:
            action = ("Correlate pool saturation with acquisition latency and verify the approved pool runbook"
                      if cause == "db_pool_exhaustion" else
                      "Correlate Redis memory pressure with evictions and verify the approved Redis runbook")

    evidence_ids = [str(memory.get("id")) for memory in memories if memory.get("id")][:3]
    if supported:
        evidence_ids.append(f"check:{check['name']}")
    recommendation = {
        "cause": cause,
        "status": status,
        "check": check,
        "action": action,
        "evidence": evidence_ids,
        "record": scorecard,
        "avoid": failed_actions,
        "needs_approval": status == "supported",
        "needs": [] if supported else ["dependency latency", "resource saturation", "recent change correlation"],
        "recent_changes": [{"type": item.type, "description": item.description, "created_at": item.created_at.isoformat()} for item in recent_changes],
        "memory_requires_reverification": requires_reverification,
        "memory_reverified": requires_reverification and supported,
    }
    steps.append(_step("recommend", "get_scorecard", {"service": incident.service, "cause": cause}, {"record": scorecard, "status": status}))

    for item in steps:
        db.add(AgentStep(
            incident_id=incident.id,
            step=item["step"],
            tool=item["tool"],
            input=json.dumps(item["input"]),
            output=json.dumps(item["output"]),
        ))
    return DiagnosisResult(memories, hypotheses, check, recommendation, steps, memory_state, tool_calls, triage)
