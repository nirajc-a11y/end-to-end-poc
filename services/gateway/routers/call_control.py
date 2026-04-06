import logging
from fastapi import APIRouter, HTTPException
from pydantic import BaseModel

from call_control import call_control, CallNotFoundError
from models.call import Call

logger = logging.getLogger(__name__)
router = APIRouter()


class InitiateRequest(BaseModel):
    call_id: str
    tenant_id: str
    phone_from: str
    phone_to: str
    livekit_room: str


class TransferRequest(BaseModel):
    agent_id: str


def _call_response(call: Call) -> dict:
    return {
        "call_id": call.call_id,
        "tenant_id": call.tenant_id,
        "phone_from": call.phone_from,
        "phone_to": call.phone_to,
        "status": call.status.value,
        "livekit_room": call.livekit_room,
        "agent_id": call.agent_id,
        "created_at": call.created_at.isoformat(),
        "updated_at": call.updated_at.isoformat(),
    }


@router.post("/calls/initiate")
async def initiate_call(body: InitiateRequest):
    call = await call_control.initiate(
        call_id=body.call_id,
        tenant_id=body.tenant_id,
        phone_from=body.phone_from,
        phone_to=body.phone_to,
        livekit_room=body.livekit_room,
    )
    return _call_response(call)


@router.post("/calls/{call_id}/connect")
async def connect_call(call_id: str):
    try:
        call = await call_control.connect(call_id)
    except CallNotFoundError:
        raise HTTPException(status_code=404, detail="Call not found")
    return _call_response(call)


@router.post("/calls/{call_id}/bridge")
async def bridge_call(call_id: str):
    try:
        call = await call_control.bridge(call_id)
    except CallNotFoundError:
        raise HTTPException(status_code=404, detail="Call not found")
    return _call_response(call)


@router.post("/calls/{call_id}/start-ai")
async def start_ai(call_id: str):
    try:
        call = await call_control.start_ai(call_id)
    except CallNotFoundError:
        raise HTTPException(status_code=404, detail="Call not found")
    return _call_response(call)


@router.post("/calls/{call_id}/stop-ai")
async def stop_ai(call_id: str):
    try:
        call = await call_control.stop_ai(call_id)
    except CallNotFoundError:
        raise HTTPException(status_code=404, detail="Call not found")
    return _call_response(call)


@router.post("/calls/{call_id}/transfer")
async def transfer_call(call_id: str, body: TransferRequest):
    try:
        call = await call_control.transfer(call_id, agent_id=body.agent_id)
    except CallNotFoundError:
        raise HTTPException(status_code=404, detail="Call not found")
    return _call_response(call)


@router.post("/calls/{call_id}/end")
async def end_call(call_id: str):
    call = await call_control.end(call_id)
    return _call_response(call)


@router.get("/calls/{call_id}/state")
async def get_call_state(call_id: str):
    call = await call_control.get_call(call_id)
    if not call:
        raise HTTPException(status_code=404, detail="Call not found")
    return _call_response(call)
