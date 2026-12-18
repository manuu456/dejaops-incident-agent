import json
import logging
import uuid
from contextlib import asynccontextmanager
from dataclasses import asdict
from datetime import datetime, timedelta

from fastapi import Depends, FastAPI, HTTPException, Query, Request
from fastapi.middleware.cors import CORSMiddleware
from sqlalchemy import func, or_, select, text, update
from sqlalchemy.exc import SQLAlchemyError
from sqlalchemy.orm import Session

from .agent import diagnose
from .auth import User, current_user, require_operator, router as auth_router
from .config import get_settings
from .db import Base, SessionLocal, engine, get_db
from .models import Action, AgentStep, Change, Incident, IncidentDiagnosis, IncidentStatus, MemoryDelivery
from .schemas import DecisionCreate, IncidentCreate, IncidentResponse, ResolveCreate
from .security import redact_untrusted
from .telemetry import azure_evidence_is_current


settings = get_settings()
logger = logging.getLogger(__name__)
EXPECTED_SCHEMA_REVISION = "0002_memory_deliveries"


def seed_database():
    if settings.schema_auto_create:
        Base.metadata.create_all(bind=engine)
    if not settings.demo_mode:
        return
    db = SessionLocal()
    try:
        now = datetime.utcnow()
        seeds = [
            dict(display_id="INC-2812", service="payment-api", title="Payment timeout spike", symptoms="P95 latency 4.2s; checkout requests timing out", logs="timeout: db pool acquire failed; pool 50/50", status=IncidentStatus.RESOLVED, cause="db_pool_exhaustion", created_at=now - timedelta(days=30)),
            dict(display_id="INC-2846", service="catalog-api", title="Redis cache miss storm", symptoms="Redis hit rate fell; cache evictions increased", logs="redis evicted_keys=1200", status=IncidentStatus.RESOLVED, cause="redis_memory_pressure", created_at=now - timedelta(days=21)),
            dict(display_id="INC-3001", service="payment-api", title="Checkout latency and timeout spike", symptoms="Checkout requests time out while the database pool is full", logs="pool 50/50; acquire waiters=37", status=IncidentStatus.OPEN, cause=None, created_at=now - timedelta(minutes=18)),
            dict(display_id="INC-3002", service="payment-api", title="Lookalike payment timeout", symptoms="Checkout timeout, but pool healthy; Redis cache evictions increasing", logs="pool 18/50; redis evictions=1204/min", status=IncidentStatus.OPEN, cause=None, created_at=now - timedelta(minutes=7)),
        ]
        seeded: dict[str, Incident] = {}
        for values in seeds:
            row = db.execute(select(Incident).where(Incident.display_id == values["display_id"])).scalar_one_or_none()
            if row is None:
                row = Incident(**values)
                db.add(row)
                db.flush()
            seeded[values["display_id"]] = row

        payment = seeded["INC-2812"]
        redis = seeded["INC-2846"]
        if payment.cause == "db_pool_exhaustion" and not payment.actions:
            db.add_all([
                Action(incident_id=payment.id, cause="db_pool_exhaustion", action="Increase pool size", result="worked", notes="Resolved in 11 minutes"),
                Action(incident_id=payment.id, cause="db_pool_exhaustion", action="Restart workers first", result="failed", notes="Did not improve the pool"),
            ])
        if redis.cause == "redis_memory_pressure" and not redis.actions:
            db.add(Action(incident_id=redis.id, cause="redis_memory_pressure", action="Scale Redis memory", result="worked", notes="Cache hit rate recovered"))
        existing_change = db.execute(select(Change).where(Change.service == "payment-api", Change.type == "deployment")).scalars().first()
        if existing_change is None:
            db.add(Change(service="payment-api", type="deployment", description="Payment API v2.18 major deploy", created_at=now - timedelta(days=6)))
        db.commit()
    finally:
        db.close()


@asynccontextmanager
async def lifespan(_: FastAPI):
    settings.validate_azure_pilot()
    seed_database()
    yield


app = FastAPI(title="DéjàOps API", version="1.0.0", lifespan=lifespan)
app.include_router(auth_router)
app.add_middleware(
    CORSMiddleware,
    allow_origins=settings.browser_origins,
    allow_credentials=True,
    allow_methods=["*"],
    allow_headers=["*"],
)


@app.middleware("http")
async def prevent_sensitive_caching(request: Request, call_next):
    response = await call_next(request)
    path = request.url.path.removeprefix(request.scope.get("root_path", ""))
    if path.startswith(("/auth/", "/incidents")):
        response.headers["Cache-Control"] = "no-store"
    return response


@app.get("/health")
def health():
    return {
        "status": "ok",
        "hindsight_configured": bool(settings.hindsight_enabled and settings.hindsight_url and settings.hindsight_api_key),
        "llm_provider": settings.llm_provider,
        "azure_monitor_enabled": settings.azure_monitor_enabled,
    }


@app.get("/ready")
def readiness(db: Session = Depends(get_db)):
    try:
        db.execute(text("SELECT 1"))
        if not settings.schema_auto_create:
            revision = db.execute(text("SELECT version_num FROM alembic_version")).scalar_one_or_none()
            if revision != EXPECTED_SCHEMA_REVISION:
                raise HTTPException(503, "Database migration required")
    except SQLAlchemyError:
        raise HTTPException(503, "Database unavailable") from None
    return {"status": "ready"}


@app.post("/incidents", response_model=IncidentResponse, dependencies=[Depends(require_operator)])
def create_incident(payload: IncidentCreate, db: Session = Depends(get_db)):
    incident = Incident(
        display_id=f"INC-{uuid.uuid4().hex[:20].upper()}",
        service=redact_untrusted(payload.service),
        environment=redact_untrusted(payload.environment),
        title=redact_untrusted(payload.title),
        symptoms=redact_untrusted(payload.symptoms),
        logs=redact_untrusted(payload.logs),
        status=IncidentStatus.OPEN,
    )
    db.add(incident)
    db.commit()
    db.refresh(incident)
    return incident


@app.get("/incidents", response_model=list[IncidentResponse], dependencies=[Depends(current_user)])
def list_incidents(
    db: Session = Depends(get_db),
    limit: int = Query(50, ge=1, le=100),
    offset: int = Query(0, ge=0, le=1_000_000),
    status: IncidentStatus | None = None,
    q: str = Query("", max_length=256),
):
    statement = select(Incident)
    if status:
        statement = statement.where(Incident.status == status)
    query = q.strip().lower()
    if query:
        statement = statement.where(or_(*(
            func.lower(column).contains(query, autoescape=True)
            for column in (Incident.display_id, Incident.title, Incident.service)
        )))
    return db.scalars(statement.order_by(Incident.created_at.desc(), Incident.id.desc())
                      .offset(offset).limit(limit)).all()


@app.get("/incidents/summary", dependencies=[Depends(current_user)])
def incident_summary(db: Session = Depends(get_db)):
    counts = {status.value: 0 for status in IncidentStatus}
    for status, count in db.execute(select(Incident.status, func.count(Incident.id)).group_by(Incident.status)):
        counts[status.value] = count
    return {**counts, "total": sum(counts.values())}


def _incident(db: Session, incident_id: str) -> Incident:
    row = db.scalar(select(Incident).where((Incident.id == incident_id) | (Incident.display_id == incident_id)))
    if row is None:
        raise HTTPException(404, "Incident not found")
    return row


@app.get("/incidents/{incident_id}", response_model=IncidentResponse, dependencies=[Depends(current_user)])
def get_incident(incident_id: str, db: Session = Depends(get_db)):
    return _incident(db, incident_id)


def _diagnosis_response(snapshot: IncidentDiagnosis) -> dict:
    return {**snapshot.result, "recommendation_id": snapshot.recommendation_id, "decision": snapshot.decision}


@app.get("/incidents/{incident_id}/diagnosis", dependencies=[Depends(current_user)])
def get_diagnosis(incident_id: str, db: Session = Depends(get_db)):
    incident = _incident(db, incident_id)
    snapshot = db.get(IncidentDiagnosis, incident.id)
    if snapshot is None:
        raise HTTPException(404, "No diagnosis recorded")
    return _diagnosis_response(snapshot)


@app.get("/incidents/{incident_id}/activity", dependencies=[Depends(current_user)])
def incident_activity(incident_id: str, db: Session = Depends(get_db)):
    incident = _incident(db, incident_id)
    entries = db.scalars(select(AgentStep).where(
        AgentStep.incident_id == incident.id, AgentStep.step.in_(["approve", "resolve"])
    ).order_by(AgentStep.id.desc()).limit(100)).all()
    activity = []
    for entry in entries:
        try:
            details = json.loads(entry.input)
            result = json.loads(entry.output)
        except (ValueError, TypeError):
            continue
        if not isinstance(details, dict) or not isinstance(result, dict):
            continue
        actor = db.get(User, details.get("reviewer_id")) if details.get("reviewer_id") else None
        activity.append({
            "id": entry.id,
            "event": entry.step,
            "actor": actor.email if actor else "Historical record",
            "mode": details.get("mode"),
            "decision": result.get("decision"),
            "result": result.get("result"),
            "cause": result.get("cause") or details.get("cause"),
            "action": result.get("action") or details.get("recommendation"),
            "reason": details.get("reason"),
            "created_at": entry.created_at,
        })
    return activity


@app.post("/incidents/{incident_id}/diagnose", dependencies=[Depends(require_operator)])
async def diagnose_incident(incident_id: str, memory: bool = True, db: Session = Depends(get_db)):
    incident = _incident(db, incident_id)
    if incident.status == IncidentStatus.RESOLVED:
        raise HTTPException(409, "Incident is already resolved")
    try:
        result = await diagnose(db, incident, memory)
    except Exception:
        logger.warning("Diagnosis failed for incident %s", incident.display_id)
        raise HTTPException(502, "Diagnosis unavailable") from None

    _require_open_incident_lock(db, incident.id)
    incident.status = IncidentStatus.INVESTIGATING
    snapshot = db.get(IncidentDiagnosis, incident.id)
    if snapshot is None:
        snapshot = IncidentDiagnosis(incident_id=incident.id)
        db.add(snapshot)
    snapshot.recommendation_id = str(uuid.uuid4())
    snapshot.result = asdict(result)
    snapshot.decision = None
    db.commit()
    return _diagnosis_response(snapshot)


def _require_open_incident_lock(db: Session, incident_id: str):
    # A conditional write serializes diagnosis, decisions and resolution on both supported databases.
    locked = db.execute(update(Incident).where(
        Incident.id == incident_id, Incident.status != IncidentStatus.RESOLVED
    ).values(status=Incident.status))
    if locked.rowcount != 1:
        raise HTTPException(409, "Incident is already resolved")


def _require_current_evidence(recommendation: dict, incident: Incident):
    check = recommendation.get("check", {})
    if check.get("source") == "simulation" and settings.demo_mode:
        return
    if check.get("source") == "azure_monitor" and azure_evidence_is_current(
        check, incident.service, incident.environment, settings
    ):
        return
    raise HTTPException(409, "Verified evidence is unavailable or stale. Run diagnosis again.")


@app.post("/incidents/{incident_id}/decision")
def record_decision(incident_id: str, payload: DecisionCreate, db: Session = Depends(get_db),
                    user: User = Depends(require_operator)):
    incident = _incident(db, incident_id)
    _require_open_incident_lock(db, incident.id)
    snapshot = db.get(IncidentDiagnosis, incident.id)
    if snapshot is None or not snapshot.result["recommendation"]["needs_approval"]:
        raise HTTPException(409, "No actionable recommendation is awaiting review")
    recommendation = snapshot.result["recommendation"]
    if payload.decision == "accepted":
        _require_current_evidence(recommendation, incident)
    if (payload.recommendation_id != snapshot.recommendation_id
            or payload.cause != recommendation["cause"] or payload.recommendation != recommendation["action"]):
        raise HTTPException(409, "Review the latest recommendation before deciding")
    if snapshot.decision == payload.decision:
        return {"status": payload.decision}
    snapshot.decision = payload.decision
    db.add(AgentStep(
        incident_id=incident.id,
        step="approve",
        tool="approval_gate",
        input=json.dumps({"recommendation_id": snapshot.recommendation_id, "reviewer_id": user.id,
                          "recommendation": recommendation["action"], "cause": recommendation["cause"]}),
        output=json.dumps({"decision": payload.decision}),
    ))
    db.commit()
    return {"status": payload.decision}


@app.post("/incidents/{incident_id}/resolve")
async def resolve_incident(incident_id: str, payload: ResolveCreate, db: Session = Depends(get_db),
                           user: User = Depends(require_operator)):
    incident = _incident(db, incident_id)
    _require_open_incident_lock(db, incident.id)
    snapshot = db.get(IncidentDiagnosis, incident.id)
    if payload.mode == "approved":
        if snapshot is None or snapshot.decision != "accepted":
            raise HTTPException(409, "Approve the latest recommendation before recording the outcome")
        if payload.recommendation_id != snapshot.recommendation_id:
            raise HTTPException(409, "The approved recommendation has changed")
        recommendation = snapshot.result["recommendation"]
        _require_current_evidence(recommendation, incident)
        if payload.cause != recommendation["cause"] or payload.action != recommendation["action"]:
            raise HTTPException(409, "Record a manual outcome when the actual cause or action differs")
    cause = redact_untrusted(payload.cause)
    action = redact_untrusted(payload.action)
    notes = redact_untrusted(payload.notes)
    incident.status = IncidentStatus.RESOLVED if payload.result == "worked" else IncidentStatus.INVESTIGATING
    if payload.result == "worked":
        incident.cause = cause
    if payload.mode == "approved":
        db.add(Action(
            incident_id=incident.id,
            cause=cause,
            action=action,
            result=payload.result,
            notes=notes,
        ))
        if payload.result == "failed":
            snapshot.decision = None
    db.add(AgentStep(incident_id=incident.id, step="resolve", tool="outcome", input=json.dumps({
        "recommendation_id": snapshot.recommendation_id if payload.mode == "approved" else None,
        "reviewer_id": user.id, "mode": payload.mode, "reason": redact_untrusted(payload.reason),
    }), output=json.dumps({"result": payload.result, "cause": cause, "action": action, "notes": notes})))
    memory_message = "Saved to local scorecard"
    if payload.mode == "manual":
        memory_message = "Saved to the incident audit history"
    elif not settings.demo_mode and settings.hindsight_enabled and settings.hindsight_url and settings.hindsight_api_key:
        db.add(MemoryDelivery(
            incident_id=incident.id,
            document_id=f"{incident.display_id}-{uuid.uuid4()}",
            display_id=incident.display_id,
            service=incident.service,
            narrative=f"Confirmed incident {incident.display_id}; service={incident.service}; cause={cause}; action={action}; result={payload.result}",
        ))
        memory_message = "Saved locally; memory delivery queued"
    db.commit()
    return {"status": incident.status.value, "memory_written": False, "memory_message": memory_message}
