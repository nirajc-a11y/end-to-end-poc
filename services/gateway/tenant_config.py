"""
Tenant configuration loader.

Fetches per-tenant AI config (system_prompt, voice, llm_model, max_tokens)
from Redis cache first, then Postgres. Returns global defaults if no
tenant-specific config exists.
"""
import json
import logging
from typing import Optional

from cache import get_redis
from db import get_pool
from config import settings

logger = logging.getLogger(__name__)

_CACHE_TTL = 300  # 5 minutes


class TenantAIConfig:
    def __init__(
        self,
        tenant_id: str,
        system_prompt: str,
        voice: str = "aura-asteria-en",
        llm_model: str = "meta-llama/llama-4-scout-17b-16e-instruct",
        max_tokens: int = 256,
    ):
        self.tenant_id = tenant_id
        self.system_prompt = system_prompt
        self.voice = voice
        self.llm_model = llm_model
        self.max_tokens = max_tokens


async def get_tenant_config(tenant_id: str) -> TenantAIConfig:
    """
    Load per-tenant AI config. Falls back to global settings defaults.
    Caches in Redis for 5 minutes.
    """
    redis = get_redis()
    cache_key = f"tenant_config:{tenant_id}"

    # Try Redis cache first
    cached = await redis.get(cache_key)
    if cached:
        try:
            data = json.loads(cached)
            return TenantAIConfig(tenant_id=tenant_id, **data)
        except Exception as e:
            logger.warning(f"Failed to parse cached tenant config for {tenant_id}: {e}")

    # Try Postgres
    try:
        pool = await get_pool()
        async with pool.acquire() as conn:
            row = await conn.fetchrow(
                """
                SELECT system_prompt, voice, llm_model, max_tokens
                FROM tenant_ai_config
                WHERE tenant_id = $1
                """,
                tenant_id,
            )
        if row:
            config_data = {
                "system_prompt": row["system_prompt"],
                "voice": row["voice"],
                "llm_model": row["llm_model"],
                "max_tokens": row["max_tokens"],
            }
            # Cache result
            await redis.set(cache_key, json.dumps(config_data), ex=_CACHE_TTL)
            return TenantAIConfig(tenant_id=tenant_id, **config_data)
    except Exception as e:
        logger.warning(f"Failed to load tenant config for {tenant_id}: {e}")

    # Fall back to global defaults
    logger.debug(f"Using global defaults for tenant {tenant_id}")
    return TenantAIConfig(
        tenant_id=tenant_id,
        system_prompt=settings.ai_system_prompt,
        voice="aura-asteria-en",
        llm_model=settings.groq_model,
        max_tokens=settings.groq_max_tokens,
    )
