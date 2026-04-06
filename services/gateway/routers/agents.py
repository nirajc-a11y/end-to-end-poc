import logging
from fastapi import APIRouter, HTTPException

from config import settings
from call_control import call_control

logger = logging.getLogger(__name__)
router = APIRouter()


def _generate_livekit_token(agent_id: str, room_name: str) -> str:
    """Generate a scoped LiveKit access token for an agent participant."""
    from livekit.api import AccessToken, VideoGrants
    token = (
        AccessToken(settings.livekit_api_key, settings.livekit_api_secret)
        .with_identity(f"agent-{agent_id}")
        .with_name(f"Agent {agent_id}")
        .with_grants(VideoGrants(
            room_join=True,
            room=room_name,
            can_publish=True,
            can_subscribe=True,
        ))
        .to_jwt()
    )
    return token


@router.post("/agents/{agent_id}/join/{call_id}")
async def agent_join(agent_id: str, call_id: str):
    """
    Generate a scoped LiveKit token for the agent, stop AI pipeline if active,
    and transition call to HUMAN_HANDOFF.
    """
    call = await call_control.get_call(call_id)
    if not call:
        raise HTTPException(status_code=404, detail="Call not found")

    if not call.livekit_room:
        raise HTTPException(status_code=409, detail="Call has no LiveKit room")

    # Stop active AI pipeline if present (import here to avoid circular import)
    from routers.ai_control import detach_pipeline
    await detach_pipeline(call_id)
    logger.info(f"[{call_id}] AI pipeline detached for agent handoff")

    # Transition call state → HUMAN_HANDOFF
    await call_control.transfer(call_id, agent_id=agent_id)

    # Generate scoped token
    token = _generate_livekit_token(agent_id, call.livekit_room)

    logger.info(f"[{call_id}] Agent {agent_id} joined")
    return {
        "token": token,
        "call_id": call_id,
        "agent_id": agent_id,
        "room": call.livekit_room,
        "livekit_url": settings.livekit_url,
    }


@router.post("/agents/{agent_id}/leave/{call_id}")
async def agent_leave(agent_id: str, call_id: str):
    """
    Agent leaves the call.
    Call remains in HUMAN_HANDOFF until ended or explicitly re-started.
    """
    call = await call_control.get_call(call_id)
    if not call:
        raise HTTPException(status_code=404, detail="Call not found")

    logger.info(f"[{call_id}] Agent {agent_id} left")
    return {"status": "left", "call_id": call_id, "agent_id": agent_id}
