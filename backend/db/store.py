import hmac
import json
import re
from datetime import UTC, datetime

from cryptography.fernet import Fernet
from pydantic import SecretStr
from sqlalchemy import or_, select
from sqlalchemy.dialects.postgresql import insert
from sqlalchemy.ext.asyncio import async_sessionmaker, create_async_engine

from .models import Message, OptOut, Shipment, Tenant


def now():
    return datetime.now(UTC)


class Store:
    def __init__(self, url: SecretStr, key: SecretStr):
        self.cipher = Fernet(key.get_secret_value())
        self.mac = hmac.digest(key.get_secret_value().encode(), b"lookup", "sha256")
        self.engine = create_async_engine(
            url.get_secret_value(), hide_parameters=True, pool_pre_ping=True,
            pool_size=5, max_overflow=5, pool_timeout=5,
            connect_args={"timeout": 5, "server_settings": {"timezone": "UTC"}},
        )
        self.sessions = async_sessionmaker(self.engine, expire_on_commit=False)

    def seal(self, value):
        return self.cipher.encrypt(json.dumps(value, sort_keys=True).encode())

    def open(self, token):
        return json.loads(self.cipher.decrypt(token))

    async def message(self, tenant, conversation_id, role, content, external_id=None):
        async with self.sessions.begin() as s:
            row = Message(tenant_id=tenant, conversation_id=conversation_id, role=role,
                          content=self.seal(content), external_id=external_id)
            s.add(row)
            await s.flush()
            return row.id

    def digest(self, value):
        return hmac.digest(self.mac, value.encode(), "sha256")

    def phone(self, phone):
        digits = re.sub("[^0-9]", "", phone)
        if len(digits) == 12 and digits.startswith("91"):
            digits = digits[2:]
        if len(digits) == 11 and digits.startswith("0"):
            digits = digits[1:]
        return self.digest("phone:" + digits) if len(digits) == 10 else None

    async def tenant(self, key: SecretStr, name=None):
        raw = key.get_secret_value()
        if not raw:
            raise ValueError("Missing credential")
        stmt = insert(Tenant).values(fingerprint=self.digest("key:" + raw),
                                     credential=self.seal(raw), name=name)
        async with self.sessions.begin() as s:
            return await s.scalar(stmt.on_conflict_do_update(
                index_elements=[Tenant.fingerprint], set_={"updated_at": now()}
            ).returning(Tenant.id))

    async def credential(self, tenant):
        async with self.sessions() as s:
            token = await s.scalar(select(Tenant.credential).where(Tenant.id == tenant))
            if not token:
                raise LookupError("Unknown tenant")
            return SecretStr(self.open(token))


async def suppressed(s, ship: Shipment):
    match = OptOut.shipment_id == ship.id
    if ship.identity_hash:
        match = or_(match, OptOut.identity_hash == ship.identity_hash)
    return ship.opted_out or bool(await s.scalar(select(OptOut.id).where(
        OptOut.tenant_id == ship.tenant_id, match).limit(1)))


async def suppress(s, ship: Shipment):
    ship.opted_out = True
    await s.execute(insert(OptOut).values(
        tenant_id=ship.tenant_id, shipment_id=ship.id, identity_hash=ship.identity_hash,
        scope="customer" if ship.identity_hash else "shipment"
    ).on_conflict_do_nothing())
