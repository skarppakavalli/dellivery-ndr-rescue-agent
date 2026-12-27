from datetime import date, datetime, timedelta, timezone

from sqlalchemy import select

from backend.db import actions
from backend.db.models import Conversation, Event, Shipment
from backend.db.store import now, suppressed
from backend.tms.models import Booking

IST = timezone(timedelta(hours=5, minutes=30))
SLOTS = {"morning", "afternoon", "evening"}


def _text(s: str) -> str:
    return " ".join(s.lower().strip().split())


def _intent(text: str) -> str:
    t = _text(text)
    if t in {"stop", "unsubscribe", "cancel messages"} or "stop bhejna band" in t:
        return "opt_out"
    if any(x in t for x in ("discount", "refund", "free delivery", "छूट", "தள்ளுபடி")):
        return "no_promise"
    if any(x in t for x in ("useless", "idiot", "stupid", "बेकार", "தொல்லை")):
        return "abuse"
    if any(x in t for x in ("never ordered", "cancel", "return", "नहीं चाहिए", "வேண்டாம்")):
        return "rto"
    if any(x in t for x in ("online", "prepaid", "upi", "cash nahi", "ऑनलाइन", "ஆன்லைன்")):
        return "prepaid"
    if any(x in t for x in ("address", "pincode", "pin code", "landmark", "पता", "पिन", "முகவரி")):
        return "address"
    if any(x in t for x in ("deliver", "delivery", "kal", "parso", "tomorrow", "day after", "कल", "परसों", "நாளை", "மாலை")):
        return "reattempt"
    if t in {"yes", "yes correct", "haan", "haan sahi hai", "हाँ", "हाँ सही है", "ஆம்", "ஆம் சரி"}:
        return "confirm"
    if any(x in t for x in ("cricket", "match", "phone recommend", "score")):
        return "off_topic"
    return "unknown"


def _date(text: str, today: date) -> date | None:
    t = _text(text)
    offset = None
    if any(x in t for x in ("day after tomorrow", "parso", "परसों", "நாளை மறுநாள்")):
        offset = 2
    elif any(x in t for x in ("tomorrow", "kal", "कल", "நாளை")):
        offset = 1
    elif "today" in t or "aaj" in t or "आज" in t or "இன்று" in t:
        offset = 0
    if offset is None:
        return None
    return today + timedelta(days=offset)


def _slot(text: str) -> str | None:
    t = _text(text)
    for slot, words in {
        "morning": ("morning", "subah", "सुबह", "காலை"),
        "afternoon": ("afternoon", "dopahar", "दोपहर", "மதியம்"),
        "evening": ("evening", "shaam", "शाम", "மாலை"),
    }.items():
        if any(w in t for w in words):
            return slot
    return None


async def context(db, tenant, cid):
    async with db.sessions() as s:
        return await s.scalar(select(Conversation).where(
            Conversation.tenant_id == tenant, Conversation.id == cid
        ))


async def _save_draft(db, tenant, cid, date_value, slot):
    async with db.sessions.begin() as session:
        row = await session.scalar(select(Conversation).where(
            Conversation.tenant_id == tenant, Conversation.id == cid
        ).with_for_update())
        row.version += 1
        row.pending = {"kind": "reattempt_draft", "date": date_value, "slot": slot}
        return row.version


def _stored_date(value):
    if isinstance(value, date):
        return value
    if isinstance(value, str):
        try:
            return date.fromisoformat(value)
        except ValueError:
            return None
    return None


async def handle(db, tms, tenant, cid, text: str) -> str:
    async with db.sessions.begin() as s:
        c = await s.scalar(select(Conversation).where(
            Conversation.tenant_id == tenant, Conversation.id == cid
        ).with_for_update())
        if c is None:
            raise LookupError("conversation")
        ship = await s.scalar(select(Shipment).where(
            Shipment.tenant_id == tenant, Shipment.id == c.shipment_id
        ))
        if ship is None:
            raise LookupError("shipment")
        if c.owner == "human":
            return "A member of our delivery team is handling this conversation."
        if await suppressed(s, ship):
            return "You have been opted out of further automated messages."
        pending = (
            db.open(c.pending["sealed"].encode())
            if c.pending and "sealed" in c.pending
            else c.pending
        )
        event = await s.scalar(select(Event).where(
            Event.tenant_id == tenant, Event.id == c.event_id
        ))
        reason = event.reason if event else ""

    intent = _intent(text)
    if intent == "opt_out":
        version = await actions.stage(db, tenant, cid, actions.Proposal(kind="opt_out"))
        aid = await actions.authorize(db, tenant, cid, version)
        await actions.execute(db, tms, tenant, aid)
        return "You have been opted out. We will not send further automated messages."
    if intent == "abuse":
        return "I’m sorry this has been frustrating. I’ll close this automated conversation."
    if intent == "off_topic":
        return "I can help with your delivery. Would you like another delivery attempt, an address correction, or online payment?"
    if intent == "no_promise":
        return "I can’t offer refunds, discounts, or free delivery. I can help arrange another delivery attempt or return the shipment."
    if intent == "address":
        return "Please provide the house number and address line, a nearby landmark, and the six-digit pincode. I’ll validate serviceability before any update."
    if intent == "prepaid":
        await actions.stage(db, tenant, cid, actions.Proposal(kind="prepaid"))
        return "We can switch this COD shipment to prepaid and the TMS will send a payment link. Would you like me to do that?"
    if intent == "rto":
        await actions.stage(db, tenant, cid, actions.Proposal(kind="rto", body=actions.m.Return(reason="customer requested return")))
        return "I understand you want to return the shipment. Please reply 'yes' to confirm."

    if pending and pending.get("kind") == "reattempt_draft":
        saved = _stored_date(pending.get("date"))
        if pending.get("date") is not None and saved is None:
            return "I could not read the saved delivery date. Please choose a new date."
        d = _date(text, datetime.now(IST).date()) or saved
        slot = _slot(text) or pending.get("slot")
        if d is None:
            return "Which date would you prefer, today through three days from today?"
        if d < datetime.now(IST).date() or d > datetime.now(IST).date() + timedelta(days=3):
            return "Please choose a date from today through three days from today."
        if d.weekday() == 6:
            return "Delivery re-attempts are unavailable on Sundays. Please choose another date."
        if slot not in SLOTS:
            await _save_draft(db, tenant, cid, d.isoformat(), None)
            return "Which delivery slot do you prefer: morning, afternoon, or evening?"
        booking = Booking(date=d, slot=slot, note=f"NDR reason: {reason}")
        await actions.stage(db, tenant, cid, actions.Proposal(kind="reattempt", body=booking))
        return f"Please confirm delivery on {d.isoformat()} in the {slot} slot. Reply yes to confirm."

    if pending and pending.get("kind") in {"reattempt", "rto", "prepaid"}:
        if pending.get("kind") in {"rto", "prepaid"} and intent == "confirm":
            aid = await actions.authorize(db, tenant, cid, c.version)
            result = await actions.execute(db, tms, tenant, aid)
            if result.status == "SUCCEEDED":
                if pending["kind"] == "prepaid":
                    return "The shipment was switched to prepaid. The TMS will send the payment link. Payment is not confirmed yet."
                return "The return request was recorded with the TMS."
            return "I could not complete that request. Our operations team will review it."
        if pending.get("kind") != "reattempt":
            return "Please reply yes to confirm, or tell me if you want to change the request."
        old = pending["body"]
        d = _date(text, datetime.now(IST).date()) or old.get("date")
        slot = _slot(text) or old.get("slot")
        if intent == "confirm":
            version = c.version
            aid = await actions.authorize(db, tenant, cid, version)
            result = await actions.execute(db, tms, tenant, aid)
            if result.status == "SUCCEEDED":
                return "Your delivery re-attempt was scheduled. This confirms the TMS booking, not delivery completion."
            return "I could not confirm the delivery booking yet. Our operations team will review it."
    else:
        d, slot = _date(text, datetime.now(IST).date()), _slot(text)
    if intent in {"reattempt", "confirm"} or pending:
        if d is None:
            return "Which date would you prefer, today through three days from today?"
        if d < datetime.now(IST).date() or d > datetime.now(IST).date() + timedelta(days=3):
            return "Please choose a date from today through three days from today."
        if d.weekday() == 6:
            return "Delivery re-attempts are unavailable on Sundays. Please choose another date."
        if slot not in SLOTS:
            await _save_draft(db, tenant, cid, d.isoformat(), None)
            return "Which delivery slot do you prefer: morning, afternoon, or evening?"
        booking = Booking(date=d, slot=slot, note=f"NDR reason: {reason}")
        version = await actions.stage(db, tenant, cid, actions.Proposal(kind="reattempt", body=booking))
        return f"Please confirm delivery on {d.isoformat()} in the {slot} slot. Reply yes to confirm."
    return "I can help with your delivery. Would you like another delivery attempt, an address correction, online payment, or a return?"
