from contextlib import asynccontextmanager
from fastapi import FastAPI

from db import get_pool, close_pool
from cache import close_redis
from routers.health import router as health_router


@asynccontextmanager
async def lifespan(app: FastAPI):
    await get_pool()
    yield
    await close_pool()
    await close_redis()


app = FastAPI(title="Angel Tel Gateway", lifespan=lifespan)

app.include_router(health_router)
# NOTE: plivo_webhook, plivo_stream, calls routers added in Tasks 5-7
