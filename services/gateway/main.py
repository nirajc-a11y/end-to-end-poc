from contextlib import asynccontextmanager
from fastapi import FastAPI

from db import get_pool, close_pool
from cache import close_redis
from routers.health import router as health_router
from routers.plivo_webhook import router as plivo_webhook_router
from routers.plivo_stream import router as plivo_stream_router
from routers.calls import router as calls_router
from routers.ai_control import router as ai_control_router


@asynccontextmanager
async def lifespan(app: FastAPI):
    await get_pool()
    yield
    await close_pool()
    await close_redis()


app = FastAPI(title="Angel Tel Gateway", lifespan=lifespan)

app.include_router(health_router)
app.include_router(plivo_webhook_router)
app.include_router(plivo_stream_router)
app.include_router(calls_router)
app.include_router(ai_control_router)
