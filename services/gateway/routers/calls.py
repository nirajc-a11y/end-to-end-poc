from fastapi import APIRouter, HTTPException
from cache import get_redis

router = APIRouter()


@router.get("/calls/{call_id}")
async def get_call(call_id: str):
    redis = get_redis()
    data = await redis.hgetall(f"call:{call_id}")
    if not data:
        raise HTTPException(status_code=404, detail="Call not found")
    return data
