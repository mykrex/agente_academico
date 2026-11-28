"""API del Agente Académico (FastAPI). Contrato: docs/GUIA_FRONTEND.md, sección 4.

POST /ask            pregunta → Answer con citas (agente + caché + historial de sesión)
GET  /healthz        Postgres, Redis y OpenSearch
GET  /admin/stats    métricas agregadas de runs (header X-Admin-Token)
GET  /admin/runs     corridas con filtros (header X-Admin-Token)
Todos los errores responden {"detail": "..."}.
"""

import asyncio
import logging
import secrets
import time
from contextlib import asynccontextmanager
from datetime import datetime
from uuid import uuid4

from fastapi import Depends, FastAPI, Header, HTTPException, Query, Request
from fastapi.responses import JSONResponse

from app import agent, cache, db, retrieval
from app.schemas import AskRequest, AskResponse, Run, Stats
from app.settings import settings

log = logging.getLogger("uvicorn.error")


@asynccontextmanager
async def lifespan(app: FastAPI):
    await db.pool.open()
    yield
    await db.pool.close()
    await cache.client.aclose()
    await retrieval.client.close()


app = FastAPI(title="Agente Académico", lifespan=lifespan)


@app.exception_handler(Exception)
async def unhandled_error(request: Request, exc: Exception):
    log.exception("Error no controlado en %s", request.url.path)
    return JSONResponse({"detail": "Error interno del servidor."}, status_code=500)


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


# ---------------------------------------------------------------- /ask


def client_ip(request: Request) -> str:
    # Detrás de nginx (y ngrok) la IP real es la primera de X-Forwarded-For.
    forwarded = request.headers.get("x-forwarded-for")
    return forwarded.split(",")[0].strip() if forwarded else (request.client.host if request.client else "unknown")


def elapsed_ms(start: float) -> int:
    return round((time.perf_counter() - start) * 1000)


@app.post("/ask", response_model=AskResponse)
async def ask(body: AskRequest, request: Request):
    start = time.perf_counter()
    if not await cache.allow_request(client_ip(request)):
        raise HTTPException(429, f"Demasiadas preguntas: máximo {settings.rate_limit_per_minute} por minuto.")

    session_id = body.session_id or uuid4()
    run = {"conversation_id": session_id, "question": body.question, "model": settings.llm_model,
           "embed_model": settings.embed_model}
    try:
        await db.ensure_conversation(session_id)
        history = await cache.get_history(str(session_id))
        # Caché de respuestas solo en el primer turno: con historial, la respuesta depende del contexto.
        answer = await cache.get_answer(body.question) if not history else None
        if answer is not None:
            run["cache_hit"] = True
        else:
            result = await agent.ask(body.question, history)
            answer = result.answer
            run.update(input_tokens=result.input_tokens, output_tokens=result.output_tokens,
                       retrieval_ms=result.retrieval_ms, llm_ms=result.llm_ms, retrieved_chunk_ids=result.chunk_ids)
            if not history:
                await cache.set_answer(body.question, answer)
        await db.save_messages(session_id, body.question, answer.answer)
        await cache.append_history(str(session_id), body.question, answer.answer)
    except Exception as e:
        # Toda falla queda registrada en runs con su error (con las métricas parciales del agente).
        if isinstance(e, agent.AgentError):
            run.update(retrieval_ms=e.retrieval_ms, llm_ms=e.llm_ms, retrieved_chunk_ids=e.chunk_ids)
        message = str(e) if isinstance(e, agent.AgentError) else f"{type(e).__name__}: {e}"
        log.error("Falla en /ask: %s", message)
        try:
            await db.insert_run(**run, latency_ms=elapsed_ms(start), error=message)
        except Exception:
            log.exception("Tampoco se pudo registrar el run")
        raise HTTPException(500, f"No se pudo generar la respuesta: {message}") from e

    latency = elapsed_ms(start)
    run_id = await db.insert_run(**run, answer=answer.answer, found_in_paper=answer.found_in_paper, latency_ms=latency)
    return AskResponse(answer=answer, session_id=session_id, latency_ms=latency,
                       cache_hit=run.get("cache_hit", False), run_id=run_id)


# ---------------------------------------------------------------- /admin


async def require_admin(x_admin_token: str | None = Header(default=None)) -> None:
    """401 si falta el header X-Admin-Token o no coincide (comparación en tiempo constante)."""
    if not x_admin_token or not secrets.compare_digest(x_admin_token.encode(), settings.admin_token.encode()):
        raise HTTPException(401, "Token de administrador inválido o faltante.")


@app.get("/admin/stats", response_model=Stats, dependencies=[Depends(require_admin)])
async def admin_stats(
    start: datetime | None = Query(None, alias="from"),
    end: datetime | None = Query(None, alias="to"),
):
    return await db.stats(start, end)


@app.get("/admin/runs", response_model=list[Run], dependencies=[Depends(require_admin)])
async def admin_runs(
    limit: int = Query(50, ge=1, le=500),
    errors_only: bool = False,
    model: str | None = None,
    start: datetime | None = Query(None, alias="from"),
    end: datetime | None = Query(None, alias="to"),
):
    return await db.runs(limit, errors_only, model, start, end)
