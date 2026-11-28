"""PostgreSQL: pool de conexiones (conversations, messages, runs)."""

from psycopg_pool import AsyncConnectionPool

from app.settings import settings

# Se abre en el lifespan de FastAPI (main.py), no al importar.
pool = AsyncConnectionPool(settings.database_url, min_size=1, max_size=5, open=False)


async def ping() -> None:
    async with pool.connection(timeout=2) as conn:
        await conn.execute("SELECT 1")
