from uuid import uuid4

from sqlalchemy import (Boolean, CheckConstraint, Column, DateTime, ForeignKey,
                        ForeignKeyConstraint, Index, Integer, LargeBinary, Numeric,
                        String, UniqueConstraint, Uuid, func)
from sqlalchemy.dialects.postgresql import JSONB
from sqlalchemy.orm import DeclarativeBase


class Base(DeclarativeBase):
    id = Column(Uuid, primary_key=True, default=uuid4)
    created_at = Column(DateTime(timezone=True), nullable=False, server_default=func.now())


class Updated:
    updated_at = Column(DateTime(timezone=True), nullable=False, server_default=func.now(), onupdate=func.now())


class Owned:
    tenant_id = Column(Uuid, ForeignKey("tenants.id"), nullable=False)


def link(table, column):
    return ForeignKeyConstraint(["tenant_id", column], [table + ".tenant_id", table + ".id"])


def stamp():
    return Column(DateTime(timezone=True))


class Tenant(Updated, Base):
    __tablename__ = "tenants"
    fingerprint = Column(LargeBinary, unique=True, nullable=False)
    credential = Column(LargeBinary, nullable=False)
    name = Column(String)


class Shipment(Owned, Updated, Base):
    __tablename__ = "shipments"
    awb = Column(String, nullable=False)
    brand = Column(String, nullable=False)
    status = Column(String)
    payment_mode = Column(String, nullable=False)
    cod_amount = Column(Integer, nullable=False)
    address = Column(LargeBinary, nullable=False)
    customer = Column(LargeBinary, nullable=False)
    identity_hash = Column(LargeBinary)
    next_attempt = Column(JSONB)
    opted_out = Column(Boolean, nullable=False, default=False)
    verified_at = stamp()
    feed_at = stamp()
    __table_args__ = (UniqueConstraint("tenant_id", "id"), UniqueConstraint("tenant_id", "awb"))


class Event(Owned, Base):
    __tablename__ = "ndr_events"
    shipment_id = Column(Uuid, nullable=False)
    external_id = Column(String, nullable=False)
    reason = Column(String, nullable=False)
    remark = Column(LargeBinary)
    attempt_no = Column(Integer, nullable=False)
    attempted_at = Column(DateTime(timezone=True), nullable=False)
    last_seen = stamp()
    feed = Column(String)
    __table_args__ = (link("shipments", "shipment_id"), UniqueConstraint("tenant_id", "external_id"),
                      UniqueConstraint("tenant_id", "id", "shipment_id"),
                      Index("event_history", "tenant_id", "shipment_id", "attempted_at"))


class Conversation(Owned, Updated, Base):
    __tablename__ = "conversations"
    shipment_id = Column(Uuid, nullable=False)
    event_id = Column(Uuid, unique=True, nullable=False)
    state = Column(String, default="NEW", nullable=False)
    owner = Column(String, default="automated", nullable=False)
    preferred = Column(String)
    detected = Column(String)
    pending = Column(JSONB)
    version = Column(Integer, default=0, nullable=False)
    first_contact = stamp()
    last_response = stamp()
    reminded_at = stamp()
    escalated_at = stamp()
    resolved_at = stamp()
    __table_args__ = (
        ForeignKeyConstraint(["tenant_id", "event_id", "shipment_id"],
                             ["ndr_events.tenant_id", "ndr_events.id", "ndr_events.shipment_id"]),
        UniqueConstraint("tenant_id", "id"), UniqueConstraint("tenant_id", "id", "shipment_id"),
        CheckConstraint("owner in ('automated','human')"),
        Index("inbox", "tenant_id", "state", "updated_at"))


class Message(Owned, Base):
    __tablename__ = "messages"
    conversation_id = Column(Uuid, nullable=False)
    role = Column(String, nullable=False)
    content = Column(LargeBinary, nullable=False)
    external_id = Column(String)
    __table_args__ = (link("conversations", "conversation_id"),
                      CheckConstraint("role in ('customer','assistant','operator')"),
                      UniqueConstraint("tenant_id", "conversation_id", "external_id"),
                      Index("messages_time", "tenant_id", "conversation_id", "created_at"))


class Work:
    conversation_id = Column(Uuid, nullable=False)
    kind = Column(String, nullable=False)
    status = Column(String, nullable=False, default="PENDING")
    attempts = Column(Integer, nullable=False, default=0)
    lease_until = stamp()
    due = stamp()


class Action(Owned, Work, Base):
    __tablename__ = "tms_actions"
    shipment_id = Column(Uuid, nullable=False)
    payload = Column(LargeBinary, nullable=False)
    idem = Column(Uuid, default=uuid4, nullable=False)
    version = Column(Integer, nullable=False)
    failure = Column(String)
    result = Column(JSONB)
    completed_at = stamp()
    __table_args__ = (
        ForeignKeyConstraint(["tenant_id", "conversation_id", "shipment_id"],
                             ["conversations.tenant_id", "conversations.id", "conversations.shipment_id"]),
        UniqueConstraint("tenant_id", "idem"),
        UniqueConstraint("tenant_id", "conversation_id", "version"),
        CheckConstraint("status in ('PENDING','IN_PROGRESS','RETRY_SCHEDULED','SUCCEEDED','FAILED','UNKNOWN_RESULT')"),
        Index("actions_due", "tenant_id", "status", "due", "lease_until"))


class Job(Owned, Work, Base):
    __tablename__ = "scheduled_jobs"
    dedup = Column(String, nullable=False)
    details = Column(JSONB)
    __table_args__ = (link("conversations", "conversation_id"),
                      UniqueConstraint("tenant_id", "dedup"),
                      Index("jobs_due", "tenant_id", "status", "due", "lease_until"))


class OptOut(Owned, Base):
    __tablename__ = "opt_outs"
    shipment_id = Column(Uuid, nullable=False)
    identity_hash = Column(LargeBinary)
    scope = Column(String, nullable=False)
    synced = Column(Boolean, default=False, nullable=False)
    __table_args__ = (link("shipments", "shipment_id"), UniqueConstraint("tenant_id", "shipment_id"),
                      Index("suppression", "tenant_id", "identity_hash"))


class Audit(Owned, Base):
    __tablename__ = "audit_events"
    shipment_id = Column(Uuid)
    conversation_id = Column(Uuid)
    kind = Column(String, nullable=False)
    actor = Column(String, nullable=False)
    details = Column(JSONB)
    __table_args__ = (link("shipments", "shipment_id"), link("conversations", "conversation_id"),
                      Index("timeline", "tenant_id", "shipment_id", "created_at"))


class Usage(Owned, Base):
    __tablename__ = "usage_events"
    conversation_id = Column(Uuid, nullable=False)
    provider = Column(String)
    model = Column(String)
    input_tokens = Column(Integer)
    output_tokens = Column(Integer)
    latency_ms = Column(Integer)
    estimated_cost = Column(Numeric(14, 6))
    __table_args__ = (link("conversations", "conversation_id"),)
