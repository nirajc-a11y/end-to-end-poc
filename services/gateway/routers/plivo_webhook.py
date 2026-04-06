import logging
from fastapi import APIRouter, Request
from fastapi.responses import Response

from config import settings
from db import get_pool
from call_control import call_control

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
    api = LiveKitAPI(
        url=settings.livekit_url,
        api_key=settings.livekit_api_key,
        api_secret=settings.livekit_api_secret,
    )
    try:
        await api.room.create_room(CreateRoomRequest(name=room_name, empty_timeout=300))
    except Exception as e:
        raise RuntimeError(f"LiveKit room creation failed: {e}") from e
    finally:
        await api.aclose()
    return room_name


@router.post("/plivo/answer")
async def plivo_answer(request: Request):
    form = await request.form()
    call_id = str(form.get("CallUUID", ""))
    phone_from = str(form.get("From", ""))
    phone_to = str(form.get("To", ""))

    if not call_id:
        logger.warning("plivo_answer received empty CallUUID — ignoring")
        from fastapi.responses import Response as _Response
        return _Response(content="<Response></Response>", media_type="application/xml")

    tenant_id = await get_tenant_id_for_number(phone_to)
    if not tenant_id:
        tenant_id = "00000000-0000-0000-0000-000000000001"

    room_name = await provision_livekit_room(tenant_id, call_id)

    await call_control.initiate(
        call_id=call_id,
        tenant_id=tenant_id,
        phone_from=phone_from,
        phone_to=phone_to,
        livekit_room=room_name,
    )
    await call_control.connect(call_id)

    host = settings.public_url.replace("https://", "").replace("http://", "")
    stream_url = f"wss://{host}/plivo/stream/{call_id}"
    xml = (
        '<?xml version="1.0" encoding="UTF-8"?>\n'
        '<Response>\n'
        f'  <Stream keepCallAlive="true" bidirectional="true">{stream_url}</Stream>\n'
        '</Response>'
    )
    return Response(content=xml, media_type="application/xml")


@router.post("/plivo/event")
async def plivo_event(request: Request):
    form = await request.form()
    call_id = str(form.get("CallUUID", ""))
    call_status = str(form.get("CallStatus", ""))

    if call_status in TERMINAL_STATUSES:
        await call_control.end(call_id)

    return {"received": True}
