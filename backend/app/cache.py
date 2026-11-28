"""Redis: caché de respuestas y de embeddings de consultas, historial de sesión, rate limit.

Claves:
  answer:<sha1(pregunta normalizada)>  Answer en JSON, solo preguntas de primer turno (TTL 10 min).
  session:<uuid>                        lista de {role, content}, últimos mensajes (TTL 24 h).
  rl:<ip>:<minuto>                      contador de requests por IP y minuto (rate limit).
  emb:<sha1>                            embeddings de consultas (lo maneja retrieval.py).
"""

import hashlib
import json
import time

import redis.asyncio as redis

from app.schemas import Answer
from app.settings import settings

client = redis.from_url(settings.redis_url, decode_responses=True)


async def ping() -> None:
    await client.ping()


# ---------------------------------------------------------------- rate limit


async def allow_request(ip: str) -> bool:
    """Ventana fija de 1 minuto por IP: True si todavía no pasa de RATE_LIMIT_PER_MINUTE."""
    key = f"rl:{ip}:{int(time.time() // 60)}"
    count = await client.incr(key)
    if count == 1:
        await client.expire(key, 60)
    return count <= settings.rate_limit_per_minute


# ---------------------------------------------------------------- caché de respuestas


def normalize(question: str) -> str:
    """'  ¿Qué es MQTT? ' y 'qué es mqtt' comparten clave."""
    return " ".join(question.lower().split()).strip("¿?¡!. ")


def answer_key(question: str) -> str:
    return "answer:" + hashlib.sha1(normalize(question).encode()).hexdigest()


async def get_answer(question: str) -> Answer | None:
    cached = await client.get(answer_key(question))
    return Answer.model_validate_json(cached) if cached else None


async def set_answer(question: str, answer: Answer) -> None:
    await client.set(answer_key(question), answer.model_dump_json(), ex=settings.answer_cache_ttl_seconds)


# ---------------------------------------------------------------- historial de sesión


async def get_history(session_id: str) -> list[dict]:
    items = await client.lrange(f"session:{session_id}", -settings.history_messages, -1)
    return [json.loads(item) for item in items]


async def append_history(session_id: str, question: str, answer: str) -> None:
    key = f"session:{session_id}"
    await client.rpush(
        key,
        json.dumps({"role": "user", "content": question}, ensure_ascii=False),
        json.dumps({"role": "assistant", "content": answer}, ensure_ascii=False),
    )
    await client.ltrim(key, -settings.history_messages, -1)
    await client.expire(key, settings.session_ttl_seconds)
