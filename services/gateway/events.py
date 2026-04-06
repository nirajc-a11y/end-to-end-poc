"""
Event bus — Redis Pub/Sub for cross-instance event broadcasting.

Channel pattern: call_events:{call_id}
Enables state change notifications and interrupt signals to reach
any gateway instance that has subscribed to a call's event channel.

Usage:
    # Publish from any instance
    await publish_event(call_id, EventType.STATE_CHANGE, {"status": "ai_active"})

    # Subscribe on the instance holding the WS connection
    async for event in subscribe_events(call_id):
        if event["type"] == EventType.AI_STOP:
            await pipeline.stop()
"""
import json
import logging
from enum import Enum
from typing import AsyncGenerator

from cache import get_redis

logger = logging.getLogger(__name__)


class EventType(str, Enum):
    INTERRUPT = "interrupt"
    STATE_CHANGE = "state_change"
    AI_STOP = "ai_stop"


def _channel(call_id: str) -> str:
    return f"call_events:{call_id}"


async def publish_event(call_id: str, event_type: EventType, data: dict) -> None:
    """Publish an event to the call's Redis Pub/Sub channel."""
    redis = get_redis()
    payload = json.dumps({
        "type": event_type.value if isinstance(event_type, EventType) else event_type,
        "call_id": call_id,
        "data": data,
    })
    try:
        await redis.publish(_channel(call_id), payload)
    except Exception as e:
        logger.warning(f"[{call_id}] Failed to publish event {event_type}: {e}")


async def subscribe_events(call_id: str) -> AsyncGenerator[dict, None]:
    """
    Async generator that yields parsed event dicts from the call's channel.

    Creates a dedicated Redis connection for Pub/Sub (required by redis-py —
    a subscribed connection can only receive, not issue other commands).

    Usage:
        async for event in subscribe_events(call_id):
            handle(event)
    """
    from cache import get_redis_url
    import redis.asyncio as aioredis

    try:
        redis_url = get_redis_url()
        subscriber = aioredis.from_url(redis_url, decode_responses=True)
        pubsub = subscriber.pubsub()
        await pubsub.subscribe(_channel(call_id))
        logger.debug(f"[{call_id}] Subscribed to {_channel(call_id)}")
        try:
            async for message in pubsub.listen():
                if message["type"] == "message":
                    try:
                        yield json.loads(message["data"])
                    except json.JSONDecodeError:
                        logger.warning(f"[{call_id}] Unparseable event: {message['data']}")
        finally:
            await pubsub.unsubscribe(_channel(call_id))
            await subscriber.aclose()
    except Exception as e:
        logger.error(f"[{call_id}] subscribe_events error: {e}")
        return
