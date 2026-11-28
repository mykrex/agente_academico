"""Latencia de POST /ask con y sin la caché de respuestas de Redis (criterio 7 de la rúbrica).

Para cada pregunta (primer turno, sin historial): borra su entrada de la caché, la pregunta una vez
(fallo de caché: corre el agente) y luego REPEATS veces más (acierto de caché). Espacia los requests
para no pasar RATE_LIMIT_PER_MINUTE.

Corre dentro de la imagen de la API (llama a http://api:8000 y usa la conexión a Redis de app.cache):

    cd infra
    docker compose run --rm --no-deps -v ../scripts:/app/scripts:ro -v ../data:/app/data \
        api python scripts/bench_cache.py

Salida: tabla markdown (stdout y data/bench_cache.md).
"""

import asyncio
import json
import math
import sys
import time
from pathlib import Path
from statistics import mean

import httpx

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))  # /app → importa el paquete app

from app import cache  # noqa: E402
from app.settings import settings  # noqa: E402

API = "http://api:8000/ask"
QUESTION_IDS = ["q02", "q06", "q12", "q16", "q17"]  # texto, texto, tabla, figura, sin respuesta
REPEATS = 3
INTERVAL = 60 / settings.rate_limit_per_minute + 0.2  # segundos entre requests


def p95(values: list[float]) -> float:
    """Percentil 95 por rango más cercano."""
    ordered = sorted(values)
    return ordered[max(math.ceil(0.95 * len(ordered)) - 1, 0)]


async def main() -> None:
    questions = {q["id"]: q for q in map(json.loads, Path("data/eval_questions.jsonl").read_text().splitlines())}
    results = []  # (id, cache_hit, latency_ms)
    async with httpx.AsyncClient(timeout=300) as http:
        for qid in QUESTION_IDS:
            question = questions[qid]["question"]
            await cache.client.delete(cache.answer_key(question))
            for i in range(1 + REPEATS):
                response = await http.post(API, json={"question": question, "session_id": None})
                response.raise_for_status()
                data = response.json()
                results.append((qid, data["cache_hit"], data["latency_ms"]))
                print(f"  {qid} #{i + 1}: cache_hit={data['cache_hit']} {data['latency_ms']} ms")
                await asyncio.sleep(INTERVAL)
    await cache.client.aclose()

    miss = [ms for _, hit, ms in results if not hit]
    hit = [ms for _, hit, ms in results if hit]
    lines = [
        f"Latencia de POST /ask ({len(QUESTION_IDS)} preguntas de primer turno; 1 sin caché + {REPEATS} con caché cada una). "
        "Latencia = `latency_ms` de la respuesta (tiempo total dentro de la API).",
        "",
        "| Caso | Requests | Promedio (ms) | p95 (ms) |",
        "|---|---|---|---|",
        f"| Sin caché (corre el agente) | {len(miss)} | {mean(miss):,.0f} | {p95(miss):,.0f} |",
        f"| Con caché de Redis | {len(hit)} | {mean(hit):,.1f} | {p95(hit):,.1f} |",
        "",
        f"Con caché la respuesta es ~{mean(miss) / mean(hit):,.0f} veces más rápida.",
        "",
        "| Pregunta | Sin caché (ms) | Con caché, promedio (ms) |",
        "|---|---|---|",
    ]
    for qid in QUESTION_IDS:
        q_miss = [ms for i, h, ms in results if i == qid and not h]
        q_hit = [ms for i, h, ms in results if i == qid and h]
        lines.append(f"| {qid} ({questions[qid]['type']}) | {mean(q_miss):,.0f} | {mean(q_hit):,.1f} |")
    report = "\n".join(lines)
    Path("data/bench_cache.md").write_text(report + "\n", encoding="utf-8")
    print("\n" + report)


if __name__ == "__main__":
    asyncio.run(main())
