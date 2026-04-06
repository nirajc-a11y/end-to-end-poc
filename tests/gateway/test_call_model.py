from models.call import Call, CallStatus


def test_call_creation(sample_call_data):
    call = Call(**sample_call_data)
    assert call.call_id == "test-call-123"
    assert call.status == CallStatus.INITIATED
    assert call.livekit_room is None


def test_call_status_transition(sample_call_data):
    call = Call(**sample_call_data)
    call.status = CallStatus.CONNECTED
    assert call.status == CallStatus.CONNECTED


def test_call_to_redis_dict(sample_call_data):
    call = Call(**sample_call_data)
    d = call.to_redis_dict()
    assert d["call_id"] == "test-call-123"
    assert d["status"] == "initiated"
    assert "updated_at" in d


def test_call_from_redis_dict(sample_call_data):
    call = Call(**sample_call_data)
    d = call.to_redis_dict()
    restored = Call.from_redis_dict(d)
    assert restored.call_id == call.call_id
    assert restored.status == call.status
    assert restored.tenant_id == call.tenant_id


def test_call_roundtrip_preserves_timestamps(sample_call_data):
    call = Call(**sample_call_data)
    d = call.to_redis_dict()
    restored = Call.from_redis_dict(d)
    assert restored.created_at == call.created_at
    assert restored.updated_at == call.updated_at
