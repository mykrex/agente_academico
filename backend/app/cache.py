"""Redis: caché de respuestas y de embeddings de consultas, historial de sesión, rate limit."""

import redis.asyncio as redis

from app.settings import settings

client = redis.from_url(settings.redis_url, decode_responses=True)


async def ping() -> None:
    await client.ping()
