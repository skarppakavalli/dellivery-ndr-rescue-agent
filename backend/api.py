from fastapi import APIRouter, HTTPException, Request
from sqlalchemy import text

router = APIRouter()


@router.get("/health")
def health() -> dict[str, str]:
    return {"status": "ok"}


@router.get("/ready")
async def ready(request: Request):
    db = request.app.state.db
    if db:
        try:
            async with db.sessions() as session:
                await session.execute(text("SELECT id FROM tenants LIMIT 0"))
            return {"status": "ready"}
        except Exception:
            pass
    raise HTTPException(503, "Database unavailable")
