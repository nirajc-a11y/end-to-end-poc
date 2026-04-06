import pytest


def test_metrics_imports():
    from observability import (
        call_duration_seconds,
        stt_latency_ms,
        llm_first_token_latency_ms,
        tts_first_chunk_latency_ms,
        interrupt_count_total,
        active_calls_gauge,
        record_call_duration,
        record_stt_latency,
        record_llm_first_token,
        record_tts_first_chunk,
        increment_interrupt_count,
    )
    assert call_duration_seconds is not None
    assert interrupt_count_total is not None


def test_record_call_duration():
    from observability import record_call_duration, call_duration_seconds
    record_call_duration(tenant_id="t-1", duration_seconds=5.0)
    # No exception = pass


def test_record_stt_latency():
    from observability import record_stt_latency
    record_stt_latency(tenant_id="t-1", latency_ms=320.0)


def test_record_llm_first_token():
    from observability import record_llm_first_token
    record_llm_first_token(tenant_id="t-1", latency_ms=450.0)


def test_record_tts_first_chunk():
    from observability import record_tts_first_chunk
    record_tts_first_chunk(tenant_id="t-1", latency_ms=200.0)


def test_increment_interrupt_count():
    from observability import increment_interrupt_count, interrupt_count_total
    before = interrupt_count_total.labels(tenant_id="t-1")._value.get()
    increment_interrupt_count(tenant_id="t-1")
    after = interrupt_count_total.labels(tenant_id="t-1")._value.get()
    assert after == before + 1


def test_active_calls_gauge():
    from observability import active_calls_gauge
    active_calls_gauge.labels(tenant_id="t-gauge").inc()
    active_calls_gauge.labels(tenant_id="t-gauge").dec()
    # No exception = pass
