import asyncio
import logging

from sqlalchemy import case
from sqlalchemy.dialects.postgresql import insert

from backend.tms.models import NDR
from .models import Conversation, Event, Shipment
from .store import Store, now, suppressed


async def ingest(db: Store, tenant, event: NDR):
    if event.attempted_at.utcoffset() is None:
        raise ValueError("Timezone required")
    seen = now()
    async with db.sessions.begin() as s:
        stmt = insert(Shipment).values(
            tenant_id=tenant, awb=event.awb, brand=event.brand, payment_mode=event.payment_mode,
            cod_amount=event.cod_amount, customer=db.seal(event.customer.model_dump()),
            address=db.seal(event.address.model_dump()), identity_hash=db.phone(event.customer.phone),
            feed_at=seen)
        # Never replace newer verified address/payment data with a feed snapshot.
        ship = await s.scalar(stmt.on_conflict_do_update(
            index_elements=[Shipment.tenant_id, Shipment.awb],
            set_={"feed_at": seen, "updated_at": seen, "brand": event.brand,
                  "cod_amount": event.cod_amount, "customer": stmt.excluded.customer,
                  "identity_hash": stmt.excluded.identity_hash,
                  "address": case((Shipment.verified_at.is_(None), stmt.excluded.address),
                                  else_=Shipment.address),
                  "payment_mode": case((Shipment.verified_at.is_(None), event.payment_mode),
                                       else_=Shipment.payment_mode)}
        ).returning(Shipment))
        event_id = await s.scalar(insert(Event).values(
            tenant_id=tenant, shipment_id=ship.id, external_id=event.ndr_id,
            reason=event.reason_code, remark=db.seal(event.courier_remark),
            attempt_no=event.attempt_no, attempted_at=event.attempted_at,
            last_seen=seen, feed="open"
        ).on_conflict_do_update(
            index_elements=[Event.tenant_id, Event.external_id],
            set_={"last_seen": seen, "feed": "open"}, where=Event.shipment_id == ship.id
        ).returning(Event.id))
        if not event_id:
            raise ValueError("Conflicting shipment association")
        if ship.status not in (None, "NDR") or await suppressed(s, ship):
            return None
        return await s.scalar(insert(Conversation).values(
            tenant_id=tenant, event_id=event_id, shipment_id=ship.id,
            preferred=event.customer.preferred_language or "en"
        ).on_conflict_do_nothing(index_elements=[Conversation.event_id]).returning(Conversation.id))


class Poller:
    def __init__(self, db, tms):
        self.db, self.tms = db, tms
        self.running = set()

    async def scan(self, tenant):
        if tenant in self.running:
            return False
        self.running.add(tenant)
        try:
            key = await self.db.credential(tenant)
            async for event in self.tms.events(key, status="open", page_delay=3):
                await ingest(self.db, tenant, event)
                await asyncio.sleep(0)
            return True
        finally:
            self.running.discard(tenant)

    async def loop(self, tenant, delay):
        while True:
            try:
                await self.scan(tenant)
            except Exception:
                logging.getLogger(__name__).warning("NDR scan interrupted, retrying after delay")
            await asyncio.sleep(delay)
