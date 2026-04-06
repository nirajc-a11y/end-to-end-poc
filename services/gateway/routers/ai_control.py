import asyncio
import json
import logging
from fastapi import APIRouter, HTTPException
from fastapi.responses import StreamingResponse

from ai.pipeline import AIPipeline
from call_control import call_control
from routers.plivo_stream import get_bridge

logger = logging.getLogger(__name__)
router = APIRouter()

# Registry: call_id → active AIPipeline
_active_pipelines: dict[str, AIPipeline] = {}


async def detach_pipeline(call_id: str) -> None:
    """Stop and discard pipeline without changing call state (used by agent handoff)."""
    pipeline = _active_pipelines.pop(call_id, None)
    if pipeline:
        await pipeline.stop()


@router.post("/calls/{call_id}/ai/start")
async def start_ai(call_id: str):
    bridge = get_bridge(call_id)
    if not bridge:
        raise HTTPException(status_code=404, detail="No active call bridge found")

    if call_id in _active_pipelines:
        return {"status": "already_running", "call_id": call_id}

    pipeline = AIPipeline(call_id=call_id, bridge=bridge)
    try:
        await pipeline.start()
    except Exception:
        logger.exception(f"[{call_id}] Failed to start AI pipeline")
        raise HTTPException(status_code=500, detail="Failed to start AI pipeline")
    _active_pipelines[call_id] = pipeline
    await call_control.start_ai(call_id)
    from events import publish_event, EventType
    await publish_event(call_id, EventType.STATE_CHANGE, {"status": "ai_active"})
    return {"status": "started", "call_id": call_id}


@router.post("/calls/{call_id}/ai/stop")
async def stop_ai(call_id: str):
    pipeline = _active_pipelines.get(call_id)
    if not pipeline:
        raise HTTPException(status_code=404, detail="No active AI pipeline for this call")

    await pipeline.stop()
    _active_pipelines.pop(call_id, None)
    await call_control.stop_ai(call_id)
    from events import publish_event, EventType
    await publish_event(call_id, EventType.STATE_CHANGE, {"status": "bridged"})
    return {"status": "stopped", "call_id": call_id}


@router.get("/calls/{call_id}/transcript")
async def transcript_stream(call_id: str):
    """SSE stream of live transcript events for a call."""
    pipeline = _active_pipelines.get(call_id)
    if not pipeline:
        raise HTTPException(status_code=404, detail="No active AI pipeline")

    queue = pipeline.subscribe_transcript()

    async def event_generator():
        try:
            while True:
                try:
                    event = await asyncio.wait_for(queue.get(), timeout=30.0)
                    yield f"data: {json.dumps(event)}\n\n"
                except asyncio.TimeoutError:
                    yield ": keepalive\n\n"
        except asyncio.CancelledError:
            pass
        finally:
            pipeline.unsubscribe_transcript(queue)

    return StreamingResponse(event_generator(), media_type="text/event-stream")
