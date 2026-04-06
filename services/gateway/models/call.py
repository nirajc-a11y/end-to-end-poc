from dataclasses import dataclass, field
from datetime import datetime, timezone
from enum import Enum
from typing import Optional


class CallStatus(str, Enum):
    INITIATED = "initiated"
    RINGING = "ringing"
    CONNECTED = "connected"
    BRIDGED = "bridged"
    AI_ACTIVE = "ai_active"
    HUMAN_HANDOFF = "human_handoff"
    ENDED = "ended"


@dataclass
class Call:
    call_id: str
    tenant_id: str
    phone_from: str
    phone_to: str
    status: CallStatus = CallStatus.INITIATED
    livekit_room: Optional[str] = None
    agent_id: Optional[str] = None
    created_at: datetime = field(default_factory=lambda: datetime.now(timezone.utc))
    updated_at: datetime = field(default_factory=lambda: datetime.now(timezone.utc))

    def __post_init__(self):
        if isinstance(self.status, str):
            self.status = CallStatus(self.status)

    def to_redis_dict(self) -> dict:
        return {
            "call_id": self.call_id,
            "tenant_id": self.tenant_id,
            "phone_from": self.phone_from,
            "phone_to": self.phone_to,
            "status": self.status.value,
            "livekit_room": self.livekit_room or "",
            "agent_id": self.agent_id or "",
            "created_at": self.created_at.isoformat(),
            "updated_at": self.updated_at.isoformat(),
        }

    @classmethod
    def from_redis_dict(cls, d: dict) -> "Call":
        return cls(
            call_id=d["call_id"],
            tenant_id=d["tenant_id"],
            phone_from=d["phone_from"],
            phone_to=d["phone_to"],
            status=CallStatus(d["status"]),
            livekit_room=d.get("livekit_room") or None,
            agent_id=d.get("agent_id") or None,
            created_at=datetime.fromisoformat(d["created_at"]),
            updated_at=datetime.fromisoformat(d["updated_at"]),
        )
