import audioop
import pytest


def test_plivo_to_livekit_transcoding():
    """Test μ-law → PCM 16kHz conversion produces valid audio bytes."""
    import sys, os
    sys.path.insert(0, os.path.join(os.path.dirname(__file__), "../../services/gateway"))
    from bridge.media_bridge import MediaBridge, PLIVO_SAMPLE_RATE, LIVEKIT_SAMPLE_RATE, SAMPLE_WIDTH, CHANNELS

    bridge = MediaBridge(call_id="test", room_name="test-room")

    # Generate 20ms of silence as μ-law (160 bytes at 8kHz)
    silence_pcm_8k = bytes(320)  # 160 samples * 2 bytes = 320 bytes of silence PCM
    mulaw_silence = audioop.lin2ulaw(silence_pcm_8k, SAMPLE_WIDTH)
    assert len(mulaw_silence) == 160  # μ-law is 1 byte per sample

    result = bridge.plivo_to_livekit(mulaw_silence)

    # At 16kHz, 20ms = 320 samples = 640 bytes
    assert len(result) > 0
    assert len(result) % SAMPLE_WIDTH == 0  # Must be aligned to sample width


def test_livekit_to_plivo_transcoding():
    """Test PCM 16kHz → μ-law 8kHz conversion."""
    import sys, os
    sys.path.insert(0, os.path.join(os.path.dirname(__file__), "../../services/gateway"))
    from bridge.media_bridge import MediaBridge, SAMPLE_WIDTH

    bridge = MediaBridge(call_id="test", room_name="test-room")

    # 20ms of silence at 16kHz = 320 samples = 640 bytes
    pcm_16k_silence = bytes(640)
    result = bridge.livekit_to_plivo(pcm_16k_silence)

    assert len(result) > 0
    # μ-law output: 1 byte per sample at 8kHz, so ~320 bytes for 20ms


def test_audio_queue_drop_when_full():
    """Test that queue_plivo_audio drops frames gracefully when full."""
    import sys, os
    sys.path.insert(0, os.path.join(os.path.dirname(__file__), "../../services/gateway"))
    from bridge.media_bridge import MediaBridge

    bridge = MediaBridge(call_id="test", room_name="test-room")

    # Fill queue to maxsize (100)
    for _ in range(100):
        bridge.queue_plivo_audio(b"chunk")

    # This should NOT raise even though queue is full
    bridge.queue_plivo_audio(b"overflow")  # Should silently drop

    # Queue should still have exactly 100 items
    assert bridge._plivo_send_queue.qsize() == 100


def test_clear_audio_queue_empties_queue():
    import sys, os
    sys.path.insert(0, os.path.join(os.path.dirname(__file__), "../../services/gateway"))
    from bridge.media_bridge import MediaBridge

    bridge = MediaBridge(call_id="test", room_name="room")
    bridge.queue_plivo_audio(b"chunk1")
    bridge.queue_plivo_audio(b"chunk2")
    assert bridge._plivo_send_queue.qsize() == 2

    bridge.clear_audio_queue()

    assert bridge._plivo_send_queue.empty()
