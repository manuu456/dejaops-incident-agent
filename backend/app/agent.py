import json
from dataclasses import dataclass
from datetime import datetime

from sqlalchemy import func, select
from sqlalchemy.orm import Session

from .config import get_settings
from .hindsight import hindsight
from .llm import rank_hypotheses
from .models import Action, AgentStep, Change, Check, Incident, IncidentStatus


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


def _read_check(name: str, incident: Incident, demo_mode: bool) -> dict:
    reading = None
    if demo_mode and incident.service == "payment-api":
        reading = _DEMO_READINGS.get((incident.display_id, incident.title, name))
    return {
        "name": name,
        "result": reading or "Verified telemetry is unavailable",
        "source": "simulation" if reading else "unavailable",
        "read_only": True,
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
            memories = await hindsight.recall(incident.service, incident.symptoms)
        except Exception:
            remote_error = True
            memories = []
        if memories:
            memory_state = {"enabled": True, "source": "hindsight", "available": True, "message": "Hindsight recall active"}
        else:
            memories = _local_memories(db, incident)
            configured = bool(settings.hindsight_url and settings.hindsight_api_key)
            message = "Hindsight unavailable; using raw incident facts" if remote_error else (
                "No Hindsight match; using raw incident facts" if configured else "Local demo memory"
            )
            memory_state = {"enabled": True, "source": "local_facts", "available": bool(memories), "message": message}
        steps.append(_step("remember", "recall_incidents", {"service": incident.service}, {"count": len(memories), "source": memory_state["source"]}))

    known = _rank_known_causes(incident.service, evidence_text)
    model_source = "deterministic"
    if known is None:
        known = await rank_hypotheses(incident.service, incident.symptoms, incident.logs)
        if known:
            model_source = "groq"
        else:
            known = [
                {"cause": "service_dependency_failure", "confidence": 55},
                {"cause": "resource_exhaustion", "confidence": 38},
                {"cause": "configuration_error", "confidence": 30},
            ]
            model_source = "saved_fallback"
    hypotheses = [dict(item) for item in known[:3]]
    steps.append(_step("hypothesize", "rank_causes", {"limit": 3}, {"causes": [h["cause"] for h in hypotheses], "source": model_source}))

    first_cause = hypotheses[0]["cause"]
    first_check_name = "redis_memory_usage" if first_cause == "redis_memory_pressure" else (
        "pool_usage" if first_cause == "db_pool_exhaustion" else "service_health"
    )
    tool_calls += 1
    check = _read_check(first_check_name, incident, settings.demo_mode)
    db.add(Check(incident_id=incident.id, name=check["name"], result=check["result"]))
    steps.append(_step("test", "run_check", {"name": check["name"]}, check))

    supported = False
    if check["name"] == "pool_usage" and "50/50" in check["result"]:
        supported = True
    elif check["name"] == "redis_memory_usage" and "96%" in check["result"]:
        supported = True
    elif check["name"] == "pool_usage" and "has capacity" in check["result"]:
        hypotheses = [
            {"cause": "redis_memory_pressure", "confidence": 79},
            {"cause": "worker_saturation", "confidence": 34},
            {"cause": "db_pool_exhaustion", "confidence": 8, "status": "rejected"},
        ]
        steps.append(_step("revise", "reject_hypothesis", {"cause": "db_pool_exhaustion"}, {"reason": check["result"]}))
        if tool_calls < MAX_TOOL_CALLS:
            tool_calls += 1
            check = _read_check("redis_memory_usage", incident, settings.demo_mode)
            db.add(Check(incident_id=incident.id, name=check["name"], result=check["result"]))
            steps.append(_step("test", "run_check", {"name": check["name"]}, check))
            supported = "96%" in check["result"]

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

    if not supported:
        status = "not_enough_evidence"
        action = "Continue diagnosis; collect dependency latency, saturation, and recent-change evidence"
    elif not memory_enabled:
        status = "limited_evidence"
        action = "Validate the observed saturation and review the service runbook before changing production"
    else:
        status = "supported"
        action = worked_action or (
            "Increase database pool size with a staged rollout" if cause == "db_pool_exhaustion"
            else "Scale Redis memory and warm the highest-traffic keys"
        )

    evidence_ids = [str(memory.get("id")) for memory in memories if memory.get("id")][:3]
    if supported:
        evidence_ids.append(f"check:{check['name']}")
    recommendation = {
        "cause": cause,
        "status": status,
        "check": check,
        "action": action,
        "evidence": evidence_ids or [f"check:{check['name']}"],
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
    db.commit()
    return DiagnosisResult(memories, hypotheses, check, recommendation, steps, memory_state, tool_calls)
