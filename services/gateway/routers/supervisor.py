import logging
from fastapi import APIRouter, HTTPException
from pydantic import BaseModel

from config import settings
from call_control import call_control
from cache import get_redis

logger = logging.getLogger(__name__)
router = APIRouter()

SUPERVISOR_MODES = {"listen", "whisper", "takeover"}


class SupervisorRequest(BaseModel):
    supervisor_id: str


def _generate_supervisor_token(supervisor_id: str, room_name: str, can_publish: bool) -> str:
    """Generate a scoped LiveKit token for a supervisor participant."""
    from livekit.api import AccessToken, VideoGrants
    token = (
        AccessToken(settings.livekit_api_key, settings.livekit_api_secret)
        .with_identity(f"supervisor-{supervisor_id}")
        .with_name(f"Supervisor {supervisor_id}")
        .with_grants(VideoGrants(
            room_join=True,
            room=room_name,
            can_publish=can_publish,
            can_subscribe=True,
        ))
        .to_jwt()
    )
    return token


async def _update_participant_permissions(
    room_name: str,
    participant_identity: str,
    can_publish: bool,
    can_subscribe: bool,
) -> None:
    """Update a participant's publish/subscribe permissions via LiveKit server API."""
    from livekit.api import LiveKitAPI, UpdateParticipantRequest, ParticipantPermission
    api = LiveKitAPI(
        url=settings.livekit_url,
        api_key=settings.livekit_api_key,
        api_secret=settings.livekit_api_secret,
    )
    try:
        await api.room.update_participant(UpdateParticipantRequest(
            room=room_name,
            identity=participant_identity,
            permission=ParticipantPermission(
                can_publish=can_publish,
                can_subscribe=can_subscribe,
            ),
        ))
    except Exception as e:
        logger.warning(f"Failed to update permissions for {participant_identity} in {room_name}: {e}")
    finally:
        await api.aclose()


async def _save_supervisor_state(call_id: str, supervisor_id: str, mode: str, room_name: str) -> None:
    redis = get_redis()
    await redis.hset(f"supervisor:{call_id}", mapping={
        "supervisor_id": supervisor_id,
        "mode": mode,
        "room_name": room_name,
    })


@router.post("/supervisor/listen/{call_id}")
async def supervisor_listen(call_id: str, body: SupervisorRequest):
    """Join call as silent observer — hears everyone, speaks to nobody."""
    call = await call_control.get_call(call_id)
    if not call:
        raise HTTPException(status_code=404, detail="Call not found")
    if not call.livekit_room:
        raise HTTPException(status_code=409, detail="Call has no LiveKit room")

    supervisor_identity = f"supervisor-{body.supervisor_id}"

    # Update supervisor permissions: listen only
    await _update_participant_permissions(
        call.livekit_room, supervisor_identity,
        can_publish=False, can_subscribe=True,
    )

    token = _generate_supervisor_token(body.supervisor_id, call.livekit_room, can_publish=False)
    await _save_supervisor_state(call_id, body.supervisor_id, "listen", call.livekit_room)

    logger.info(f"[{call_id}] Supervisor {body.supervisor_id} joined (listen)")
    return {
        "token": token,
        "mode": "listen",
        "call_id": call_id,
        "supervisor_id": body.supervisor_id,
        "room": call.livekit_room,
        "livekit_url": settings.livekit_url,
    }


@router.post("/supervisor/whisper/{call_id}")
async def supervisor_whisper(call_id: str, body: SupervisorRequest):
    """Upgrade to whisper mode — agent hears supervisor, caller does not."""
    call = await call_control.get_call(call_id)
    if not call:
        raise HTTPException(status_code=404, detail="Call not found")
    if not call.livekit_room:
        raise HTTPException(status_code=409, detail="Call has no LiveKit room")

    supervisor_identity = f"supervisor-{body.supervisor_id}"

    # Enable supervisor publishing
    await _update_participant_permissions(
        call.livekit_room, supervisor_identity,
        can_publish=True, can_subscribe=True,
    )

    await _save_supervisor_state(call_id, body.supervisor_id, "whisper", call.livekit_room)
    logger.info(f"[{call_id}] Supervisor {body.supervisor_id} → whisper mode")
    return {"mode": "whisper", "call_id": call_id, "supervisor_id": body.supervisor_id}


@router.post("/supervisor/takeover/{call_id}")
async def supervisor_takeover(call_id: str, body: SupervisorRequest):
    """Barge in — all participants hear supervisor."""
    call = await call_control.get_call(call_id)
    if not call:
        raise HTTPException(status_code=404, detail="Call not found")
    if not call.livekit_room:
        raise HTTPException(status_code=409, detail="Call has no LiveKit room")

    supervisor_identity = f"supervisor-{body.supervisor_id}"

    # Enable full publish+subscribe for supervisor
    await _update_participant_permissions(
        call.livekit_room, supervisor_identity,
        can_publish=True, can_subscribe=True,
    )

    await _save_supervisor_state(call_id, body.supervisor_id, "takeover", call.livekit_room)
    logger.info(f"[{call_id}] Supervisor {body.supervisor_id} → takeover mode")
    return {"mode": "takeover", "call_id": call_id, "supervisor_id": body.supervisor_id}


@router.post("/supervisor/release/{call_id}")
async def supervisor_release(call_id: str, body: SupervisorRequest):
    """Return supervisor to listen mode."""
    call = await call_control.get_call(call_id)
    if not call:
        raise HTTPException(status_code=404, detail="Call not found")
    if not call.livekit_room:
        raise HTTPException(status_code=409, detail="Call has no LiveKit room")

    supervisor_identity = f"supervisor-{body.supervisor_id}"

    # Revert to listen-only
    await _update_participant_permissions(
        call.livekit_room, supervisor_identity,
        can_publish=False, can_subscribe=True,
    )

    await _save_supervisor_state(call_id, body.supervisor_id, "listen", call.livekit_room)
    logger.info(f"[{call_id}] Supervisor {body.supervisor_id} → released to listen")
    return {"mode": "listen", "call_id": call_id, "supervisor_id": body.supervisor_id}
