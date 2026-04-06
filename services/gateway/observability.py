"""
Prometheus metrics for the Angel Tel gateway.

All metrics are labeled by tenant_id to support multi-tenant dashboards.
"""
from prometheus_client import Counter, Gauge, Histogram

# Call lifecycle
call_duration_seconds = Histogram(
    "call_duration_seconds",
    "Total call duration in seconds",
    ["tenant_id"],
    buckets=[30, 60, 120, 300, 600, 1800, 3600],
)

active_calls_gauge = Gauge(
    "active_calls",
    "Number of currently active calls",
    ["tenant_id"],
)

# AI pipeline latencies (milliseconds)
stt_latency_ms = Histogram(
    "stt_latency_ms",
    "STT final transcript latency in milliseconds",
    ["tenant_id"],
    buckets=[50, 100, 200, 300, 500, 750, 1000, 1500, 3000],
)

llm_first_token_latency_ms = Histogram(
    "llm_first_token_latency_ms",
    "LLM first token latency in milliseconds",
    ["tenant_id"],
    buckets=[50, 100, 200, 300, 500, 750, 1000, 1500, 3000],
)

tts_first_chunk_latency_ms = Histogram(
    "tts_first_chunk_latency_ms",
    "TTS first audio chunk latency in milliseconds",
    ["tenant_id"],
    buckets=[50, 100, 200, 300, 500, 750, 1000],
)

# Interrupt events
interrupt_count_total = Counter(
    "interrupt_count_total",
    "Total number of caller interrupts detected",
    ["tenant_id"],
)


# Convenience helpers — pass tenant_id="unknown" if not available

def record_call_duration(tenant_id: str, duration_seconds: float) -> None:
    call_duration_seconds.labels(tenant_id=tenant_id).observe(duration_seconds)


def record_stt_latency(tenant_id: str, latency_ms: float) -> None:
    stt_latency_ms.labels(tenant_id=tenant_id).observe(latency_ms)


def record_llm_first_token(tenant_id: str, latency_ms: float) -> None:
    llm_first_token_latency_ms.labels(tenant_id=tenant_id).observe(latency_ms)


def record_tts_first_chunk(tenant_id: str, latency_ms: float) -> None:
    tts_first_chunk_latency_ms.labels(tenant_id=tenant_id).observe(latency_ms)


def increment_interrupt_count(tenant_id: str) -> None:
    interrupt_count_total.labels(tenant_id=tenant_id).inc()
