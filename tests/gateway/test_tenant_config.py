import pytest
import json
from unittest.mock import AsyncMock, MagicMock, patch


@pytest.fixture
def mock_redis():
    r = AsyncMock()
    r.get = AsyncMock(return_value=None)
    r.set = AsyncMock()
    return r


@pytest.fixture
def mock_pool():
    conn = AsyncMock()
    conn.fetchrow = AsyncMock(return_value=None)
    pool = MagicMock()
    pool.acquire = MagicMock()
    pool.acquire.return_value.__aenter__ = AsyncMock(return_value=conn)
    pool.acquire.return_value.__aexit__ = AsyncMock(return_value=False)
    return pool, conn


def test_tenant_ai_config_imports():
    from tenant_config import TenantAIConfig, get_tenant_config
    assert TenantAIConfig is not None
    assert get_tenant_config is not None


@pytest.mark.asyncio
async def test_cache_hit_returns_without_db_call(mock_redis, mock_pool):
    pool, conn = mock_pool
    cached_data = json.dumps({
        "system_prompt": "cached prompt",
        "voice": "aura-luna-en",
        "llm_model": "meta-llama/llama-4-scout-17b-16e-instruct",
        "max_tokens": 128,
    })
    mock_redis.get = AsyncMock(return_value=cached_data)

    with patch("tenant_config.get_redis", return_value=mock_redis), \
         patch("tenant_config.get_pool", AsyncMock(return_value=pool)):
        from tenant_config import get_tenant_config
        config = await get_tenant_config("tenant-1")

    assert config.system_prompt == "cached prompt"
    assert config.voice == "aura-luna-en"
    # Pool should NOT have been acquired (cache hit)
    conn.fetchrow.assert_not_called()


@pytest.mark.asyncio
async def test_db_hit_returns_config_and_caches(mock_redis, mock_pool):
    pool, conn = mock_pool
    conn.fetchrow = AsyncMock(return_value={
        "system_prompt": "db prompt",
        "voice": "aura-asteria-en",
        "llm_model": "meta-llama/llama-4-scout-17b-16e-instruct",
        "max_tokens": 256,
    })

    with patch("tenant_config.get_redis", return_value=mock_redis), \
         patch("tenant_config.get_pool", AsyncMock(return_value=pool)):
        from tenant_config import get_tenant_config
        config = await get_tenant_config("tenant-2")

    assert config.system_prompt == "db prompt"
    # Redis.set should have been called to populate cache
    mock_redis.set.assert_called_once()
    call_args = mock_redis.set.call_args
    assert "tenant_config:tenant-2" in str(call_args)


@pytest.mark.asyncio
async def test_db_miss_returns_global_defaults(mock_redis, mock_pool):
    pool, conn = mock_pool
    conn.fetchrow = AsyncMock(return_value=None)  # no row

    with patch("tenant_config.get_redis", return_value=mock_redis), \
         patch("tenant_config.get_pool", AsyncMock(return_value=pool)):
        from tenant_config import get_tenant_config
        config = await get_tenant_config("unknown-tenant")

    # Should fall back to settings defaults — system_prompt is non-empty
    assert config.system_prompt  # not empty
    assert config.tenant_id == "unknown-tenant"


@pytest.mark.asyncio
async def test_db_exception_returns_global_defaults(mock_redis, mock_pool):
    pool, conn = mock_pool
    conn.fetchrow = AsyncMock(side_effect=Exception("DB down"))

    with patch("tenant_config.get_redis", return_value=mock_redis), \
         patch("tenant_config.get_pool", AsyncMock(return_value=pool)):
        from tenant_config import get_tenant_config
        config = await get_tenant_config("tenant-err")

    # Should not raise; returns defaults
    assert config is not None
    assert config.tenant_id == "tenant-err"
