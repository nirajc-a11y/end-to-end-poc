"""
CallControl — centralized call state machine.

All call state mutations go through this class. No other module writes
call status to Redis or Postgres directly. This prevents split-brain
and ensures idempotent state transitions.

State machine:
    INITIATED → CONNECTED → BRIDGED → AI_ACTIVE → HUMAN_HANDOFF → ENDED
                                              ↘ BRIDGED (stop_ai)
    Any state → ENDED (idempotent)
"""
import logging
from datetime import datetime, timezone

from cache import get_redis
from db import get_pool
from models.call import Call, CallStatus

logger = logging.getLogger(__name__)

# Valid forward transitions — any state → ENDED is always allowed
_TRANSITIONS: dict[CallStatus, set[CallStatus]] = {
    CallStatus.INITIATED:      {CallStatus.CONNECTED, CallStatus.ENDED},
    CallStatus.RINGING:        {CallStatus.CONNECTED, CallStatus.ENDED},
    CallStatus.CONNECTED:      {CallStatus.BRIDGED, CallStatus.ENDED},
    CallStatus.BRIDGED:        {CallStatus.AI_ACTIVE, CallStatus.ENDED},
    CallStatus.AI_ACTIVE:      {CallStatus.BRIDGED, CallStatus.HUMAN_HANDOFF, CallStatus.ENDED},
    CallStatus.HUMAN_HANDOFF:  {CallStatus.ENDED},
    CallStatus.ENDED:          set(),  # terminal
}


class CallNotFoundError(Exception):
    pass


class CallControl:
    """Owns all call state transitions. Writes to both Redis and Postgres."""

    async def _load(self, call_id: str) -> Call:
        """Load call from Redis. Raises CallNotFoundError if missing."""
        redis = get_redis()
        data = await redis.hgetall(f"call:{call_id}")
        if not data:
            raise CallNotFoundError(f"Call {call_id!r} not found")
        return Call.from_redis_dict(data)

    async def _save(self, call: Call) -> None:
        """Write call state to Redis (always) and update Postgres status."""
        call.updated_at = datetime.now(timezone.utc)
        redis = get_redis()
        await redis.hset(f"call:{call.call_id}", mapping=call.to_redis_dict())

        pool = await get_pool()
        async with pool.acquire() as conn:
            await conn.execute(
                "UPDATE calls SET status = $1, agent_id = $2, updated_at = now() WHERE call_id = $3",
                call.status.value,
                call.agent_id,
                call.call_id,
            )

    def _can_transition(self, current: CallStatus, target: CallStatus) -> bool:
        return target in _TRANSITIONS.get(current, set())

    async def initiate(
        self,
        call_id: str,
        tenant_id: str,
        phone_from: str,
        phone_to: str,
        livekit_room: str,
    ) -> Call:
        """Create a new call record in INITIATED state."""
        call = Call(
            call_id=call_id,
            tenant_id=tenant_id,
            phone_from=phone_from,
            phone_to=phone_to,
            status=CallStatus.INITIATED,
            livekit_room=livekit_room,
        )
        redis = get_redis()
        await redis.hset(f"call:{call_id}", mapping=call.to_redis_dict())
        await redis.expire(f"call:{call_id}", 86400)

        pool = await get_pool()
        async with pool.acquire() as conn:
            await conn.execute(
                """
                INSERT INTO calls (call_id, tenant_id, phone_from, phone_to, status, livekit_room)
                VALUES ($1, $2, $3, $4, $5, $6)
                ON CONFLICT (call_id) DO NOTHING
                """,
                call_id, tenant_id, phone_from, phone_to,
                call.status.value, livekit_room,
            )

        logger.info(f"[{call_id}] Call initiated (tenant={tenant_id})")
        return call

    async def connect(self, call_id: str) -> Call:
        """Mark call as CONNECTED (Plivo answered)."""
        call = await self._load(call_id)
        if call.status == CallStatus.CONNECTED:
            return call  # idempotent
        if self._can_transition(call.status, CallStatus.CONNECTED):
            call.status = CallStatus.CONNECTED
            await self._save(call)
            logger.info(f"[{call_id}] Call connected")
        else:
            logger.warning(f"[{call_id}] Invalid transition {call.status} → CONNECTED (ignored)")
        return call

    async def bridge(self, call_id: str) -> Call:
        """Mark call as BRIDGED (WebSocket media bridge established)."""
        call = await self._load(call_id)
        if call.status == CallStatus.BRIDGED:
            return call  # idempotent
        if self._can_transition(call.status, CallStatus.BRIDGED):
            call.status = CallStatus.BRIDGED
            await self._save(call)
            logger.info(f"[{call_id}] Call bridged")
        else:
            logger.warning(f"[{call_id}] Invalid transition {call.status} → BRIDGED (ignored)")
        return call

    async def start_ai(self, call_id: str) -> Call:
        """Mark call as AI_ACTIVE (AI pipeline attached)."""
        call = await self._load(call_id)
        if call.status == CallStatus.AI_ACTIVE:
            return call  # idempotent
        if self._can_transition(call.status, CallStatus.AI_ACTIVE):
            call.status = CallStatus.AI_ACTIVE
            await self._save(call)
            logger.info(f"[{call_id}] AI activated")
        else:
            logger.warning(f"[{call_id}] Invalid transition {call.status} → AI_ACTIVE (ignored)")
        return call

    async def stop_ai(self, call_id: str) -> Call:
        """Return call to BRIDGED after AI pipeline detached."""
        call = await self._load(call_id)
        if call.status == CallStatus.BRIDGED:
            return call  # idempotent
        if self._can_transition(call.status, CallStatus.BRIDGED):
            call.status = CallStatus.BRIDGED
            await self._save(call)
            logger.info(f"[{call_id}] AI deactivated — back to bridged")
        else:
            logger.warning(f"[{call_id}] Invalid transition {call.status} → BRIDGED (ignored)")
        return call

    async def transfer(self, call_id: str, agent_id: str) -> Call:
        """Transfer call to human agent — HUMAN_HANDOFF state."""
        call = await self._load(call_id)
        if call.status == CallStatus.HUMAN_HANDOFF:
            return call  # idempotent
        if self._can_transition(call.status, CallStatus.HUMAN_HANDOFF):
            call.status = CallStatus.HUMAN_HANDOFF
            call.agent_id = agent_id
            await self._save(call)
            logger.info(f"[{call_id}] Call transferred to agent {agent_id}")
        else:
            logger.warning(f"[{call_id}] Invalid transition {call.status} → HUMAN_HANDOFF (ignored)")
        return call

    async def end(self, call_id: str) -> Call:
        """Terminate call — ENDED state (idempotent)."""
        try:
            call = await self._load(call_id)
        except CallNotFoundError:
            return Call(
                call_id=call_id, tenant_id="", phone_from="",
                phone_to="", status=CallStatus.ENDED,
            )
        if call.status == CallStatus.ENDED:
            return call  # idempotent

        call.status = CallStatus.ENDED
        await self._save(call)

        redis = get_redis()
        await redis.expire(f"call:{call_id}", 300)

        logger.info(f"[{call_id}] Call ended")
        return call

    async def get_call(self, call_id: str) -> Call | None:
        """Load call state from Redis. Returns None if not found."""
        redis = get_redis()
        data = await redis.hgetall(f"call:{call_id}")
        if not data:
            return None
        return Call.from_redis_dict(data)


# Module-level singleton — import and use directly
call_control = CallControl()
