import logging
from contextlib import asynccontextmanager

from fastapi import FastAPI

from backend.api import router
from backend.tms.client import TMS
from backend.config import Settings

logging.basicConfig(level=logging.INFO, format="%(levelname)s %(name)s %(message)s")
logging.getLogger("uvicorn.access").disabled = True
logging.getLogger("httpx").setLevel(logging.WARNING)
logger = logging.getLogger(__name__)


@asynccontextmanager
async def lifespan(app: FastAPI):
    app.state.settings = Settings()
    logger.info("NDR service started")
    async with TMS(app.state.settings) as tms:
        app.state.tms = tms
        yield
    logger.info("NDR service stopped")


app = FastAPI(title="Dellivery NDR Rescue Agent", lifespan=lifespan)
app.include_router(router)
