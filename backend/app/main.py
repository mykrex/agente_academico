"""API del Agente Académico (FastAPI)."""

import asyncio
from contextlib import asynccontextmanager

from fastapi import FastAPI
from fastapi.responses import JSONResponse

from app import cache, db, retrieval


@asynccontextmanager
async def lifespan(app: FastAPI):
    await db.pool.open()
    yield
    await db.pool.close()
    await cache.client.aclose()
    await retrieval.client.close()


app = FastAPI(title="Agente Académico", lifespan=lifespan)


@app.get("/healthz")
async def healthz():
    """200 si Postgres, Redis y OpenSearch responden; 503 si alguno falla."""
    checks = {}
    for name, ping in {"postgres": db.ping, "redis": cache.ping, "opensearch": retrieval.ping}.items():
        try:
            await asyncio.wait_for(ping(), timeout=3)
            checks[name] = "ok"
        except Exception as e:
            checks[name] = f"error: {type(e).__name__}"
    ok = all(v == "ok" for v in checks.values())
    return JSONResponse({"status": "ok" if ok else "degraded", "checks": checks}, status_code=200 if ok else 503)
