import asyncio
import json
import logging
from fastapi import APIRouter, WebSocket, WebSocketDisconnect

from bridge.media_bridge import MediaBridge
from call_control import call_control

logger = logging.getLogger(__name__)
router = APIRouter()

# Registry: call_id → active MediaBridge
_active_bridges: dict[str, "MediaBridge"] = {}


def get_bridge(call_id: str) -> "MediaBridge | None":
    return _active_bridges.get(call_id)


@router.websocket("/plivo/stream/{call_id}")
async def plivo_stream(websocket: WebSocket, call_id: str):
    await websocket.accept()
    logger.info(f"[{call_id}] Plivo WS connected")

    call = await call_control.get_call(call_id)
    room_name = call.livekit_room if call else f"unknown:{call_id}"

    bridge = MediaBridge(call_id=call_id, room_name=room_name)
    _active_bridges[call_id] = bridge

    try:
        await bridge.connect()
        await call_control.bridge(call_id)

        try:
            async with asyncio.TaskGroup() as tg:
                tg.create_task(_receive_from_plivo(websocket, bridge, call_id))
                tg.create_task(_send_to_plivo(websocket, bridge, call_id))
        except* WebSocketDisconnect:
            pass
        except* Exception as eg:
            for exc in eg.exceptions:
                logger.error(f"[{call_id}] Bridge task error: {exc}")

    except Exception as e:
        logger.error(f"[{call_id}] Bridge setup error: {e}")
    finally:
        await bridge.disconnect()
        if _active_bridges.get(call_id) is bridge:
            _active_bridges.pop(call_id, None)
        await call_control.end(call_id)
        logger.info(f"[{call_id}] Bridge cleaned up")


async def _receive_from_plivo(websocket: WebSocket, bridge: MediaBridge, call_id: str):
    """Receive audio and control messages from Plivo WS and push audio to LiveKit."""
    while True:
        message = await websocket.receive()
        if message["type"] == "websocket.disconnect":
            bridge._running = False
            raise WebSocketDisconnect()
        if "text" in message:
            try:
                msg = json.loads(message["text"])
                logger.debug(f"[{call_id}] Plivo control: {msg.get('event')}")
            except Exception:
                pass
        elif "bytes" in message and message["bytes"]:
            await bridge.push_plivo_audio(message["bytes"])


async def _send_to_plivo(websocket: WebSocket, bridge: MediaBridge, call_id: str):
    """Send queued audio (TTS) back to Plivo."""
    while bridge._running:
        chunk = await bridge.get_plivo_audio()
        if chunk:
            await websocket.send_bytes(chunk)
        else:
            await asyncio.sleep(0.01)
