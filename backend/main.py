import asyncio
import logging
from contextlib import asynccontextmanager

from fastapi import FastAPI

from backend.api import router
from backend.db.ingestion import Poller
from backend.db.store import Store
from backend.tms.client import TMS
from backend.config import Settings

logging.basicConfig(level=logging.INFO, format="%(levelname)s %(name)s %(message)s")
logging.getLogger("uvicorn.access").disabled = True
logging.getLogger("httpx").setLevel(logging.WARNING)
logger = logging.getLogger(__name__)


@asynccontextmanager
async def lifespan(app: FastAPI):
    settings = app.state.settings = Settings()
    db = app.state.db = None
    if settings.database_url and settings.encryption_key:
        db = app.state.db = Store(settings.database_url, settings.encryption_key)
    task = None
    try:
        async with TMS(settings) as tms:
            app.state.tms = tms
            try:
                if settings.polling_enabled:
                    if not db or not settings.tms_api_key:
                        raise RuntimeError("Polling requires database, encryption and TMS configuration")
                    tenant = await db.tenant(settings.tms_api_key, "development")
                    poller = app.state.poller = Poller(db, tms)
                    task = asyncio.create_task(poller.loop(tenant, settings.poll_interval_seconds))
                logger.info("NDR service started")
                yield
            finally:
                if task:
                    task.cancel()
                    await asyncio.gather(task, return_exceptions=True)
    finally:
        if db:
            await db.engine.dispose()
        logger.info("NDR service stopped")


app = FastAPI(title="Dellivery NDR Rescue Agent", lifespan=lifespan)
app.include_router(router)
