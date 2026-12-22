from datetime import timedelta
from typing import Literal

from pydantic import BaseModel, ConfigDict, model_validator
from sqlalchemy import and_, or_, select, update

from backend.tms import models as m
from backend.tms.exceptions import Permanent, Transient, UncertainWrite
from .models import Action, Audit, Conversation, OptOut, Shipment
from .store import now, suppress, suppressed

DELAYS = (30, 120)
LEASE = timedelta(minutes=5)
MAX_AGE = timedelta(minutes=15)


class Proposal(BaseModel):
    model_config = ConfigDict(frozen=True, extra="forbid", hide_input_in_errors=True)
    kind: Literal["reattempt", "address", "rto", "prepaid", "opt_out"]
    body: m.Booking | m.Correction | m.Return | None = None

    @model_validator(mode="after")
    def validate_body(self):
        expected = {"reattempt": m.Booking, "address": m.Correction, "rto": m.Return}
        if type(self.body) is not expected.get(self.kind, type(None)):
            raise ValueError("Action payload mismatch")
        return self


async def conversation(s, tenant, cid):
    return (await s.scalars(select(Conversation).where(
        Conversation.tenant_id == tenant, Conversation.id == cid
    ).with_for_update())).one()


async def stage(db, tenant, cid, proposal: Proposal):
    async with db.sessions.begin() as s:
        c = await conversation(s, tenant, cid)
        if proposal.kind == "opt_out":
            # Consent withdrawal takes effect even if the caller stops before dispatch.
            ship = (await s.scalars(select(Shipment).where(
                Shipment.tenant_id == tenant, Shipment.id == c.shipment_id
            ).with_for_update())).one()
            await suppress(s, ship)
        c.version += 1
        c.pending = {"kind": proposal.kind, "sealed": db.seal(proposal.model_dump(mode="json")).decode()}
        return c.version


async def authorize(db, tenant, cid, version):
    """Trusted caller supplies the version authorized by customer or operator."""
    async with db.sessions.begin() as s:
        c = await conversation(s, tenant, cid)
        old = await s.scalar(select(Action.id).where(
            Action.tenant_id == tenant, Action.conversation_id == cid, Action.version == version))
        if old:
            return old
        if not c.pending or c.version != version:
            raise ValueError("Stale authorization")
        ship = (await s.scalars(select(Shipment).where(
            Shipment.tenant_id == tenant, Shipment.id == c.shipment_id
        ).with_for_update())).one()
        payload = c.pending["sealed"].encode()
        kind = db.open(payload)["kind"]
        if kind == "opt_out":
            await suppress(s, ship)
        elif await suppressed(s, ship) or await s.scalar(select(Action.id).where(
            Action.tenant_id == tenant, Action.shipment_id == ship.id,
            Action.status.not_in(["SUCCEEDED", "FAILED"]), Action.kind != "opt_out").limit(1)):
            raise ValueError("Shipment blocked")
        action = Action(tenant_id=tenant, shipment_id=ship.id, conversation_id=cid,
                        kind=kind, version=version, payload=payload, due=now())
        s.add(action)
        c.pending = None
        await s.flush()
        return action.id


def manual(a, reason):
    a.status, a.failure = "UNKNOWN_RESULT", reason
    a.lease_until = a.due = None


async def resume_due(db, tms, tenant, limit=10):
    """One bounded recovery pass. execute rechecks eligibility under a row lock."""
    at = now()
    async with db.sessions() as s:
        ids = (await s.scalars(select(Action.id).where(Action.tenant_id == tenant, or_(
            and_(Action.status.in_(["PENDING", "RETRY_SCHEDULED"]), Action.due <= at),
            and_(Action.status == "IN_PROGRESS", Action.lease_until <= at)
        )).order_by(Action.created_at).limit(limit))).all()
    return [await execute(db, tms, tenant, aid) for aid in ids]


async def execute(db, tms, tenant, action_id, *, clock=now):
    at = clock()
    query = select(Action).where(Action.tenant_id == tenant, Action.id == action_id)
    async with db.sessions.begin() as s:
        a = (await s.scalars(query.with_for_update())).one()
        if a.status == "IN_PROGRESS":
            if a.lease_until <= at:
                manual(a, "expired_lease")
            return a
        if a.status not in ("PENDING", "RETRY_SCHEDULED") or a.due > at:
            return a
        if at - a.created_at >= MAX_AGE:
            manual(a, "review_age")
            return a
        ship = (await s.scalars(select(Shipment).where(
            Shipment.id == a.shipment_id, Shipment.tenant_id == tenant))).one()
        if a.kind != "opt_out" and await suppressed(s, ship):
            a.status, a.failure, a.completed_at = "FAILED", "suppressed", at
            return a
        a.status, a.lease_until = "IN_PROGRESS", at + LEASE
        a.attempts += 1
        proposal = Proposal.model_validate(db.open(a.payload))
        args = () if proposal.body is None else (proposal.body,)

    # Both the action and claim have committed before any network I/O.
    key = await db.credential(tenant)
    result = None
    try:
        result = await getattr(tms, proposal.kind)(key, ship.awb, *args, idem=str(a.idem))
    except UncertainWrite:
        outcome = "uncertain"
    except Permanent:
        outcome = "permanent"
    except Transient:
        outcome = "transient"

    at = clock()
    async with db.sessions.begin() as s:
        current = (await s.scalars(query.with_for_update())).one()
        if current.status != "IN_PROGRESS" or current.attempts != a.attempts:
            return current
        current.lease_until = current.due = None
        if result is not None:
            current.status, current.completed_at, current.failure = "SUCCEEDED", at, None
            current.result = result.model_dump(mode="json", exclude={"address", "payment_link", "awb"})
            await s.execute(update(Shipment).where(
                Shipment.tenant_id == tenant, Shipment.id == a.shipment_id
            ).values(status=result.status, address=db.seal(result.address.model_dump()),
                     next_attempt=current.result["next_attempt"], verified_at=at,
                     payment_mode=result.payment_mode, opted_out=Shipment.opted_out | result.opted_out))
            if result.opted_out:
                await s.execute(update(OptOut).where(
                    OptOut.tenant_id == tenant, OptOut.shipment_id == a.shipment_id
                ).values(synced=True))
        elif outcome == "uncertain":
            manual(current, outcome)
        elif outcome == "transient" and a.attempts <= len(DELAYS):
            current.status, current.failure = "RETRY_SCHEDULED", outcome
            current.due = at + timedelta(seconds=DELAYS[a.attempts - 1])
        else:
            current.status, current.failure, current.completed_at = "FAILED", outcome, at
        s.add(Audit(tenant_id=tenant, shipment_id=a.shipment_id, conversation_id=a.conversation_id,
                    actor="system", kind=current.status, details={"action": str(a.id)}))
        return current
