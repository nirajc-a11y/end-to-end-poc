import logging
from typing import Optional
from fastapi import APIRouter, HTTPException

from cache import get_redis
from models.call import Call

logger = logging.getLogger(__name__)
router = APIRouter()


@router.get("/calls")
async def list_calls(status: Optional[str] = None, tenant_id: Optional[str] = None):
    """List all calls from Redis. Optionally filter by status and/or tenant_id."""
    redis = get_redis()
    keys = await redis.keys("call:*")
    calls = []
    for key in keys:
        key_str = key.decode() if isinstance(key, bytes) else key
        data = await redis.hgetall(key_str)
        if not data:
            continue
        try:
            call = Call.from_redis_dict(data)
        except Exception:
            continue
        if status and call.status.value != status:
            continue
        if tenant_id and call.tenant_id != tenant_id:
            continue
        calls.append({
            "call_id": call.call_id,
            "tenant_id": call.tenant_id,
            "phone_from": call.phone_from,
            "phone_to": call.phone_to,
            "status": call.status.value,
            "livekit_room": call.livekit_room,
            "agent_id": call.agent_id,
            "created_at": call.created_at.isoformat(),
            "updated_at": call.updated_at.isoformat(),
        })
    return calls


@router.get("/calls/{call_id}")
async def get_call(call_id: str):
    redis = get_redis()
    data = await redis.hgetall(f"call:{call_id}")
    if not data:
        raise HTTPException(status_code=404, detail="Call not found")
    return data
