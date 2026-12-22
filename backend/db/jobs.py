from datetime import timedelta

from sqlalchemy import and_, or_, select, update
from sqlalchemy.dialects.postgresql import insert

from .models import Job
from .store import now


async def enqueue(db, tenant, conversation, kind, due, dedup):
    async with db.sessions.begin() as s:
        stmt = insert(Job).values(tenant_id=tenant, conversation_id=conversation, kind=kind,
                                  due=due, dedup=dedup)
        return await s.scalar(stmt.on_conflict_do_update(
            index_elements=[Job.tenant_id, Job.dedup], set_={"dedup": dedup},
            where=and_(Job.conversation_id == conversation, Job.kind == kind)
        ).returning(Job.id))


async def claim(db, tenant, at=None):
    at = at or now()
    async with db.sessions.begin() as s:
        job = await s.scalar(select(Job).where(Job.tenant_id == tenant, or_(
            and_(Job.status.in_(["PENDING", "RETRY_SCHEDULED"]), Job.due <= at),
            and_(Job.status == "IN_PROGRESS", Job.lease_until <= at)
        )).order_by(Job.due).limit(1).with_for_update(skip_locked=True))
        if job:
            job.status = "IN_PROGRESS"
            job.attempts += 1
            job.lease_until = at + timedelta(minutes=2)
        return job


async def finish(db, tenant, job, *, retry_at=None):
    async with db.sessions.begin() as s:
        return await s.scalar(update(Job).where(
            Job.tenant_id == tenant, Job.id == job.id, Job.status == "IN_PROGRESS",
            Job.attempts == job.attempts, Job.lease_until > now()
        ).values(status="RETRY_SCHEDULED" if retry_at else "SUCCEEDED",
                 due=retry_at, lease_until=None).returning(Job.id))


async def cancel(db, tenant, job_id):
    async with db.sessions.begin() as s:
        return await s.scalar(update(Job).where(
            Job.tenant_id == tenant, Job.id == job_id, Job.status != "SUCCEEDED"
        ).values(status="CANCELLED", lease_until=None).returning(Job.id))
