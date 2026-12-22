import logging
from contextlib import asynccontextmanager

from fastapi import FastAPI

from backend.api import router
from backend.config import Settings

logging.basicConfig(level=logging.INFO, format="%(levelname)s %(name)s %(message)s")
logging.getLogger("uvicorn.access").disabled = True
logging.getLogger("httpx").setLevel(logging.WARNING)
logger = logging.getLogger(__name__)


@asynccontextmanager
async def lifespan(app: FastAPI):
    app.state.settings = Settings()
    logger.info("NDR service started")
    yield
    logger.info("NDR service stopped")


app = FastAPI(title="Dellivery NDR Rescue Agent", lifespan=lifespan)
app.include_router(router)
