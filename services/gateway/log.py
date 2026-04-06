"""
Structured JSON logger for the Angel Tel gateway.

Usage:
    from log import get_logger
    logger = get_logger(__name__)
    logger.info("stt_final", extra={
        "call_id": call_id,
        "tenant_id": tenant_id,
        "event": "stt_final",
        "latency_ms": 320,
    })
"""
import logging
import json
import sys
from datetime import datetime, timezone


class StructuredFormatter(logging.Formatter):
    """Formats log records as single-line JSON with standard context fields."""

    def format(self, record: logging.LogRecord) -> str:
        payload = {
            "ts": datetime.now(timezone.utc).isoformat(),
            "level": record.levelname,
            "service": "gateway",
            "logger": record.name,
            "message": record.getMessage(),
        }
        # Merge extra context fields if present
        for field in ("call_id", "tenant_id", "event", "latency_ms"):
            val = getattr(record, field, None)
            if val is not None:
                payload[field] = val
        if record.exc_info:
            payload["exc"] = self.formatException(record.exc_info)
        return json.dumps(payload)


def get_logger(name: str) -> logging.Logger:
    """Return a logger configured with the structured JSON formatter."""
    logger = logging.getLogger(name)
    if not logger.handlers:
        handler = logging.StreamHandler(sys.stdout)
        handler.setFormatter(StructuredFormatter())
        logger.addHandler(handler)
    return logger
