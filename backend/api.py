from uuid import UUID

from fastapi import APIRouter, HTTPException, Request
from pydantic import BaseModel, Field, SecretStr
from sqlalchemy import select

from backend.db.ingestion import ingest
from backend.db.models import Conversation, Event, Message
from backend.db.store import now
from backend.tms.exceptions import Permanent, Transient, UncertainWrite
from backend.conversation.service import handle

router = APIRouter()


class StartConversation(BaseModel):
    awb: str = Field(pattern=r"^[A-Za-z0-9_-]+$")
    tms_api_key: SecretStr = Field(repr=False)


class CustomerMessage(BaseModel):
    text: str = Field(min_length=1, max_length=4000)


def greeting(language: str | None) -> str:
    language = (language or "en").lower()

    greetings = {
        "ta": "வணக்கம்! உங்கள் டெலிவரியில் ஒரு சிக்கல் ஏற்பட்டுள்ளது. அதை சரிசெய்ய நான் உதவலாமா?",
        "hi": "नमस्ते! आपकी डिलीवरी में एक समस्या आई है। क्या मैं इसे ठीक करने में आपकी मदद कर सकता हूँ?",
        "hinglish": "Namaste! Aapki delivery mein ek issue aaya hai. Kya main ise resolve karne mein help kar sakta hoon?",
    }

    return greetings.get(
        language,
        "Hello! We noticed an issue with your delivery. Can I help you resolve it?",
    )


@router.get("/health")
def health() -> dict[str, str]:
    return {"status": "ok"}


@router.get("/ready")
async def ready(request: Request):
    db = request.app.state.db
    if db:
        try:
            async with db.sessions() as session:
                await session.execute(select(1))
            return {"status": "ready"}
        except Exception:
            pass
    raise HTTPException(503, "Database unavailable")


@router.post("/api/eval/conversations")
async def start_conversation(body: StartConversation, request: Request):
    settings = request.app.state.settings

    if not settings.eval_enabled:
        raise HTTPException(404, "Not found")

    db = request.app.state.db
    if not db:
        raise HTTPException(503, "Database unavailable")

    try:
        # Bind this conversation to the exact evaluator-supplied key.
        tenant = await db.tenant(body.tms_api_key, "evaluation")

        # Fetch the NDR using this key, never the development polling key.
        page = await request.app.state.tms.page(
            body.tms_api_key,
            status=None,
            awb=body.awb,
        )

        event = next(
            (item for item in page.data if item.awb == body.awb),
            None,
        )

        if event is None:
            raise HTTPException(404, "NDR event not found")

        # Ingestion is idempotent. It may return None when the conversation
        # already exists, so look up the persisted conversation afterwards.
        await ingest(db, tenant, event)

        async with db.sessions.begin() as session:
            conversation = await session.scalar(
                select(Conversation)
                .join(
                    Event,
                    (Conversation.tenant_id == Event.tenant_id)
                    & (Conversation.event_id == Event.id),
                )
                .where(
                    Conversation.tenant_id == tenant,
                    Event.external_id == event.ndr_id,
                )
                .with_for_update()
            )

            if conversation is None:
                raise HTTPException(
                    409, "Conversation unavailable for this shipment"
                )

            # Only create the initial greeting once, even if the evaluator
            # repeats the start request.
            if conversation.first_contact is None:
                initial = greeting(event.customer.preferred_language)
                conversation.first_contact = now()
                session.add(
                    Message(
                        tenant_id=tenant,
                        conversation_id=conversation.id,
                        role="assistant",
                        content=db.seal(initial),
                    )
                )
            else:
                initial = await session.scalar(
                    select(Message.content)
                    .where(
                        Message.tenant_id == tenant,
                        Message.conversation_id == conversation.id,
                        Message.role == "assistant",
                    )
                    .order_by(Message.created_at)
                    .limit(1)
                )
                initial = db.open(initial) if initial else greeting(
                    event.customer.preferred_language
                )

            conversation_id = conversation.id

        return {
            "conversation_id": str(conversation_id),
            "messages": [{"text": initial}],
        }

    except HTTPException:
        raise
    except Permanent:
        raise HTTPException(400, "Invalid TMS request") from None
    except (Transient, UncertainWrite):
        raise HTTPException(502, "TMS temporarily unavailable") from None


@router.post("/api/eval/conversations/{conversation_id}/messages")
async def receive_message(
    conversation_id: UUID,
    body: CustomerMessage,
    request: Request,
):
    if not request.app.state.settings.eval_enabled:
        raise HTTPException(404, "Not found")

    db = request.app.state.db
    if not db:
        raise HTTPException(503, "Database unavailable")
    async with db.sessions() as session:
        conversation = await session.scalar(select(Conversation).where(
            Conversation.id == conversation_id
        ))
    if conversation is None:
        raise HTTPException(404, "Conversation not found")
    tenant = conversation.tenant_id
    try:
        await db.message(tenant, conversation_id, "customer", body.text)
        reply = await handle(db, request.app.state.tms, tenant, conversation_id, body.text)
        await db.message(tenant, conversation_id, "assistant", reply)
        return {"messages": [{"text": reply}]}
    except LookupError:
        raise HTTPException(404, "Conversation not found") from None
    except ValueError as error:
        raise HTTPException(409, str(error)) from None
    except (Permanent, Transient, UncertainWrite):
        reply = "I could not complete that delivery update. Our operations team will review it."
        await db.message(tenant, conversation_id, "assistant", reply)
        return {"messages": [{"text": reply}]}
