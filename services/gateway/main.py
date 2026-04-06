from contextlib import asynccontextmanager
from fastapi import FastAPI

from db import get_pool, close_pool
from cache import close_redis
from middleware import TenantMiddleware
from routers.health import router as health_router
from routers.plivo_webhook import router as plivo_webhook_router
from routers.plivo_stream import router as plivo_stream_router
from routers.calls import router as calls_router
from routers.ai_control import router as ai_control_router
from routers.call_control import router as call_control_router
from routers.agents import router as agents_router
from routers.supervisor import router as supervisor_router


@asynccontextmanager
async def lifespan(app: FastAPI):
    await get_pool()
    yield
    await close_pool()
    await close_redis()


app = FastAPI(title="Angel Tel Gateway", lifespan=lifespan)

app.add_middleware(TenantMiddleware)

app.include_router(health_router)
app.include_router(plivo_webhook_router)
app.include_router(plivo_stream_router)
app.include_router(calls_router)
app.include_router(ai_control_router)
app.include_router(call_control_router)
app.include_router(agents_router)
app.include_router(supervisor_router)
