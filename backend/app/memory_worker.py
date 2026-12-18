"""Deliver persisted memory outcomes with retry and idempotent document IDs."""
import asyncio
import logging
import uuid
from datetime import datetime, timedelta

from sqlalchemy import select, update
from sqlalchemy.orm import sessionmaker

from .config import get_settings
from .db import SessionLocal
from .hindsight import hindsight
from .models import MemoryDelivery


logger = logging.getLogger(__name__)


async def deliver_batch(sessions: sessionmaker = SessionLocal, limit: int = 20) -> tuple[int, int]:
    settings = get_settings()
    if settings.demo_mode or not settings.hindsight_enabled or not settings.hindsight_url or not settings.hindsight_api_key:
        return 0, 0
    delivered, retried = 0, 0
    for _ in range(limit):
        now = datetime.utcnow()
        lease = str(uuid.uuid4())
        with sessions.begin() as db:
            row = db.scalar(select(MemoryDelivery).where(
                MemoryDelivery.delivered_at.is_(None), MemoryDelivery.available_at <= now
            ).order_by(MemoryDelivery.available_at, MemoryDelivery.id).limit(1))
            if row is None:
                break
            claimed = db.execute(update(MemoryDelivery).where(
                MemoryDelivery.id == row.id, MemoryDelivery.delivered_at.is_(None),
                MemoryDelivery.available_at <= now,
            ).values(available_at=now + timedelta(minutes=2), lease_id=lease,
                     attempts=MemoryDelivery.attempts + 1))
            if claimed.rowcount != 1:
                continue
            row_id, document_id, service = row.id, row.document_id, row.service
            display_id, narrative, attempts = row.display_id, row.narrative, row.attempts
        try:
            await hindsight.retain(display_id, service, narrative, document_id=document_id)
        except Exception as error:
            delay = min(3600, 30 * 2 ** min(attempts, 7))
            with sessions.begin() as db:
                db.execute(update(MemoryDelivery).where(
                    MemoryDelivery.id == row_id, MemoryDelivery.lease_id == lease
                ).values(available_at=datetime.utcnow() + timedelta(seconds=delay), lease_id=None))
            retried += 1
            logger.warning("Memory delivery deferred (%s)", type(error).__name__)
        else:
            with sessions.begin() as db:
                db.execute(update(MemoryDelivery).where(
                    MemoryDelivery.id == row_id, MemoryDelivery.lease_id == lease
                ).values(delivered_at=datetime.utcnow(), lease_id=None))
            delivered += 1
    return delivered, retried


if __name__ == "__main__":
    successes, failures = asyncio.run(deliver_batch())
    print(f"Delivered {successes}; deferred {failures}")
