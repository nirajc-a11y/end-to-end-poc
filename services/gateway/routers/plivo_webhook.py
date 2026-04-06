import logging
from fastapi import APIRouter, Request
from fastapi.responses import Response

from config import settings
from db import get_pool
from cache import get_redis
from models.call import Call, CallStatus

logger = logging.getLogger(__name__)
router = APIRouter()

TERMINAL_STATUSES = {"completed", "busy", "failed", "no-answer", "canceled"}


async def get_tenant_id_for_number(phone_to: str) -> str | None:
    pool = await get_pool()
    async with pool.acquire() as conn:
        row = await conn.fetchrow(
            "SELECT tenant_id FROM phone_numbers WHERE number = $1", phone_to
        )
    return str(row["tenant_id"]) if row else None


async def provision_livekit_room(tenant_id: str, call_id: str) -> str:
    from livekit.api import LiveKitAPI, CreateRoomRequest
    room_name = f"{tenant_id}:{call_id}"
    try:
        api = LiveKitAPI(
            url=settings.livekit_url,
            api_key=settings.livekit_api_key,
            api_secret=settings.livekit_api_secret,
        )
        await api.room.create_room(CreateRoomRequest(name=room_name, empty_timeout=300))
        await api.aclose()
    except Exception as e:
        raise RuntimeError(f"LiveKit room creation failed: {e}") from e
    return room_name


async def create_call_record(call: Call) -> None:
    pool = await get_pool()
    async with pool.acquire() as conn:
        await conn.execute(
            """
            INSERT INTO calls (call_id, tenant_id, phone_from, phone_to, status, livekit_room)
            VALUES ($1, $2, $3, $4, $5, $6)
            ON CONFLICT (call_id) DO NOTHING
            """,
            call.call_id, call.tenant_id, call.phone_from,
            call.phone_to, call.status.value, call.livekit_room,
        )
    redis = get_redis()
    await redis.hset(f"call:{call.call_id}", mapping=call.to_redis_dict())
    await redis.expire(f"call:{call.call_id}", 86400)


async def end_call_record(call_id: str) -> None:
    pool = await get_pool()
    async with pool.acquire() as conn:
        await conn.execute(
            "UPDATE calls SET status = 'ended', updated_at = now() WHERE call_id = $1",
            call_id,
        )
    redis = get_redis()
    await redis.hset(f"call:{call_id}", mapping={"status": "ended"})


@router.post("/plivo/answer")
async def plivo_answer(request: Request):
    form = await request.form()
    call_id = str(form.get("CallUUID", ""))
    phone_from = str(form.get("From", ""))
    phone_to = str(form.get("To", ""))

    tenant_id = await get_tenant_id_for_number(phone_to)
    if not tenant_id:
        tenant_id = "00000000-0000-0000-0000-000000000001"

    room_name = await provision_livekit_room(tenant_id, call_id)

    call = Call(
        call_id=call_id,
        tenant_id=tenant_id,
        phone_from=phone_from,
        phone_to=phone_to,
        status=CallStatus.CONNECTED,
        livekit_room=room_name,
    )
    await create_call_record(call)

    # Strip https:// prefix for wss:// URL
    host = settings.public_url.replace("https://", "").replace("http://", "")
    stream_url = f"wss://{host}/plivo/stream/{call_id}"
    xml = f'<?xml version="1.0" encoding="UTF-8"?>\n<Response>\n  <Stream keepCallAlive="true" bidirectional="true">{stream_url}</Stream>\n</Response>'

    return Response(content=xml, media_type="application/xml")


@router.post("/plivo/event")
async def plivo_event(request: Request):
    form = await request.form()
    call_id = str(form.get("CallUUID", ""))
    call_status = str(form.get("CallStatus", ""))

    if call_status in TERMINAL_STATUSES:
        await end_call_record(call_id)

    return {"received": True}
