"""PostgreSQL: conversations, messages y runs (fuente de datos de /admin). Esquema en infra/init.sql."""

from datetime import datetime
from uuid import UUID

from psycopg.rows import dict_row
from psycopg_pool import AsyncConnectionPool

from app.settings import settings

# Se abre en el lifespan de FastAPI (main.py), no al importar.
pool = AsyncConnectionPool(settings.database_url, min_size=1, max_size=5, open=False, kwargs={"row_factory": dict_row})

# Filtro de rango de fechas común a /admin (from/to opcionales).
RANGE = "(%(from)s::timestamptz IS NULL OR created_at >= %(from)s) AND (%(to)s::timestamptz IS NULL OR created_at < %(to)s)"


async def ping() -> None:
    async with pool.connection(timeout=2) as conn:
        await conn.execute("SELECT 1")


# ---------------------------------------------------------------- /ask


async def ensure_conversation(conversation_id: UUID) -> None:
    """Crea la conversación si es nueva; si ya existe, actualiza last_seen."""
    async with pool.connection() as conn:
        await conn.execute(
            "INSERT INTO conversations (id) VALUES (%s) ON CONFLICT (id) DO UPDATE SET last_seen = now()",
            (conversation_id,),
        )


async def save_messages(conversation_id: UUID, question: str, answer: str) -> None:
    # clock_timestamp() avanza en cada fila: la pregunta queda antes que la respuesta.
    async with pool.connection() as conn:
        await conn.execute(
            """INSERT INTO messages (conversation_id, role, content, created_at)
               VALUES (%(c)s, 'user', %(q)s, clock_timestamp()), (%(c)s, 'assistant', %(a)s, clock_timestamp())""",
            {"c": conversation_id, "q": question, "a": answer},
        )


async def insert_run(
    *,
    question: str,
    conversation_id: UUID | None = None,
    answer: str | None = None,
    found_in_paper: bool | None = None,
    input_tokens: int | None = None,
    output_tokens: int | None = None,
    latency_ms: int | None = None,
    retrieval_ms: int | None = None,
    llm_ms: int | None = None,
    cache_hit: bool = False,
    model: str | None = None,
    embed_model: str | None = None,
    retrieved_chunk_ids: list[str] | None = None,
    error: str | None = None,
) -> UUID:
    params = {k: v for k, v in locals().items()}
    columns = ", ".join(params)
    values = ", ".join(f"%({k})s" for k in params)
    async with pool.connection() as conn:
        row = await (await conn.execute(f"INSERT INTO runs ({columns}) VALUES ({values}) RETURNING id", params)).fetchone()
    return row["id"]


# ---------------------------------------------------------------- /admin


async def stats(start: datetime | None, end: datetime | None) -> dict:
    params = {"from": start, "to": end}
    async with pool.connection() as conn:
        totals = await (
            await conn.execute(
                f"""SELECT count(*)                                               AS total_runs,
                           coalesce(sum(input_tokens), 0)                         AS input_tokens,
                           coalesce(sum(output_tokens), 0)                        AS output_tokens,
                           coalesce(avg(latency_ms), 0)                           AS avg_latency_ms,
                           coalesce(percentile_cont(0.95) WITHIN GROUP (ORDER BY latency_ms), 0) AS p95_latency_ms,
                           coalesce(avg(retrieval_ms), 0)                         AS avg_retrieval_ms,  -- NULL en cache hits
                           coalesce(avg(llm_ms), 0)                               AS avg_llm_ms,
                           coalesce(avg(cache_hit::int), 0)                       AS cache_hit_rate,
                           count(*) FILTER (WHERE error IS NOT NULL)              AS error_count
                    FROM runs WHERE {RANGE}""",
                params,
            )
        ).fetchone()
        conversations = await (
            await conn.execute(f"SELECT count(*) AS n FROM conversations WHERE {RANGE}", params)
        ).fetchone()
        by_model = await (
            await conn.execute(
                f"""SELECT coalesce(model, '') AS model, count(*) AS runs,
                           coalesce(sum(input_tokens), 0) AS input_tokens, coalesce(sum(output_tokens), 0) AS output_tokens
                    FROM runs WHERE {RANGE} GROUP BY 1 ORDER BY runs DESC""",
                params,
            )
        ).fetchall()
        # Una fila por hora, también las horas sin actividad. Sin rango: las últimas 24 h.
        activity = await (
            await conn.execute(
                """WITH bounds AS (
                       SELECT date_trunc('hour', coalesce(%(from)s::timestamptz, now() - interval '23 hours')) AS lo,
                              date_trunc('hour', coalesce(%(to)s::timestamptz, now())) AS hi)
                   SELECT h AS hour, count(r.id) AS runs
                   FROM bounds
                   CROSS JOIN generate_series(bounds.lo, bounds.hi, interval '1 hour') AS h
                   LEFT JOIN runs r ON date_trunc('hour', r.created_at) = h
                   GROUP BY h ORDER BY h""",
                params,
            )
        ).fetchall()
    return {**totals, "total_conversations": conversations["n"], "by_model": by_model, "activity": activity}


async def runs(limit: int, errors_only: bool, model: str | None, start: datetime | None, end: datetime | None) -> list[dict]:
    async with pool.connection() as conn:
        cursor = await conn.execute(
            f"""SELECT id, created_at, conversation_id, question, answer, found_in_paper,
                       coalesce(input_tokens, 0) AS input_tokens, coalesce(output_tokens, 0) AS output_tokens,
                       coalesce(latency_ms, 0) AS latency_ms, coalesce(retrieval_ms, 0) AS retrieval_ms,
                       coalesce(llm_ms, 0) AS llm_ms, cache_hit, coalesce(model, '') AS model, error
                FROM runs
                WHERE {RANGE}
                  AND (NOT %(errors_only)s OR error IS NOT NULL)
                  AND (%(model)s::text IS NULL OR model = %(model)s)
                ORDER BY created_at DESC
                LIMIT %(limit)s""",
            {"from": start, "to": end, "errors_only": errors_only, "model": model, "limit": limit},
        )
        return await cursor.fetchall()
