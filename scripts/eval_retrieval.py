"""Evaluación de la recuperación: Hit@5 y MRR@5 de bm25 / knn / hybrid, con la pregunta original
(español) y con la consulta reescrita en inglés por el LLM (lo mismo que hará el agente).

Corre dentro de la imagen de la API (usa backend/app/retrieval.py, OpenSearch, Redis, vLLM y Ollama):

    cd infra
    docker compose run --rm --no-deps -v ../scripts:/app/scripts:ro -v ../data:/app/data \
        api python scripts/eval_retrieval.py --questions data/eval_questions.sample.jsonl

Entrada (una pregunta por línea):
    {id, type: text|table|figure|none, question, expected_section, expected_page, expected_answer}
Acierto = un chunk del top-5 que coincide con lo esperado:
    text:          la section del chunk contiene expected_section ("3.2.1. MQTT").
    table/figure:  el caption empieza con expected_section ("Table 8", "Fig. 3"),
                   o el chunk es de ese kind y está en expected_page.
    none:          no cuenta para Hit@5; se reporta aparte (puntaje del top-1).
Salidas: tabla markdown (stdout y data/eval_retrieval.md) y detalle en data/eval_retrieval_results.csv.
Las traducciones se guardan en data/eval_queries_en.jsonl y se reutilizan (evaluación reproducible).
"""

import argparse
import asyncio
import csv
import json
import re
import sys
import time
from pathlib import Path
from statistics import mean

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))  # /app → importa el paquete app

from app import cache, retrieval  # noqa: E402
from app.settings import settings  # noqa: E402

K = 5
MODES = ["bm25", "knn", "hybrid"]
LANGS = {"es": "pregunta original (es)", "en": "consulta traducida (en)"}


def load_jsonl(path: Path) -> list[dict]:
    if not path.exists():
        return []
    return [json.loads(line) for line in path.read_text(encoding="utf-8").splitlines() if line.strip()]


async def english_queries(questions: list[dict], cache_path: Path) -> dict[str, str]:
    """pregunta → consulta en inglés. Solo llama al LLM para las preguntas que no están en la caché."""
    cached = {row["question"]: row["query_en"] for row in load_jsonl(cache_path)}
    with cache_path.open("a", encoding="utf-8") as f:
        for q in questions:
            if q["question"] not in cached:
                cached[q["question"]] = await retrieval.rewrite_query(q["question"])
                row = {"id": q["id"], "question": q["question"], "query_en": cached[q["question"]], "model": settings.llm_model}
                f.write(json.dumps(row, ensure_ascii=False) + "\n")
                print(f"  traducida {q['id']}: {cached[q['question']]}")
    return cached


def is_hit(chunk, q: dict) -> bool:
    expected = q["expected_section"]
    if q["type"] == "text":
        return expected in chunk.section
    caption_match = bool(chunk.caption) and re.match(rf"{re.escape(expected)}\b", chunk.caption) is not None
    return caption_match or (chunk.kind == q["type"] and chunk.page == q.get("expected_page"))


def describe(chunk) -> str:
    label = chunk.caption[:20] if chunk.caption else chunk.section.split(" / ")[-1][:30]
    return f"{chunk.id}:{chunk.kind}:p{chunk.page}:{label}"


async def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("--questions", default="data/eval_questions.jsonl", type=Path)
    parser.add_argument("--queries-cache", default="data/eval_queries_en.jsonl", type=Path)
    parser.add_argument("--out-csv", default="data/eval_retrieval_results.csv", type=Path)
    parser.add_argument("--out-md", default="data/eval_retrieval.md", type=Path)
    args = parser.parse_args()

    questions = load_jsonl(args.questions)
    answerable = [q for q in questions if q["type"] != "none"]
    unanswerable = [q for q in questions if q["type"] == "none"]
    print(f"{len(questions)} preguntas de {args.questions} ({len(answerable)} con respuesta, {len(unanswerable)} sin respuesta)")

    queries_en = await english_queries(questions, args.queries_cache)
    stats_before = await retrieval.embed_cache_stats()

    rows, timings = [], {m: [] for m in MODES}
    for q in questions:
        for lang in LANGS:
            query = q["question"] if lang == "es" else queries_en[q["question"]]
            for mode in MODES:
                start = time.perf_counter()
                chunks = await retrieval.SEARCHES[mode](query, K)
                timings[mode].append((time.perf_counter() - start) * 1000)
                rank = next((i for i, c in enumerate(chunks, start=1) if is_hit(c, q)), 0) if q["type"] != "none" else ""
                rows.append({
                    "id": q["id"], "type": q["type"], "lang": lang, "mode": mode, "query": query,
                    "expected_section": q["expected_section"], "expected_page": q.get("expected_page"),
                    "hit_rank": rank, "top1_score": round(chunks[0].score, 4) if chunks else "",
                    "top5": " | ".join(describe(c) for c in chunks),
                })

    stats_after = await retrieval.embed_cache_stats()
    args.out_csv.parent.mkdir(parents=True, exist_ok=True)
    with args.out_csv.open("w", newline="", encoding="utf-8") as f:
        writer = csv.DictWriter(f, fieldnames=rows[0].keys())
        writer.writeheader()
        writer.writerows(rows)

    # ---- tabla principal (solo preguntas con respuesta)
    lines = [
        f"Recuperación sobre {len(answerable)} preguntas con respuesta ({args.questions.name}); "
        f"top-{K}, híbrida = RRF (k={retrieval.RRF_K}) sobre el top-{retrieval.CANDIDATES} de cada método.",
        "",
        "| Método | Consulta | Hit@5 | MRR@5 |",
        "|---|---|---|---|",
    ]
    for lang, lang_label in LANGS.items():
        for mode in MODES:
            ranks = [r["hit_rank"] for r in rows if r["lang"] == lang and r["mode"] == mode and r["type"] != "none"]
            hit = mean(1.0 if r else 0.0 for r in ranks) if ranks else 0.0
            mrr = mean(1.0 / r if r else 0.0 for r in ranks) if ranks else 0.0
            lines.append(f"| {mode} | {lang_label} | {hit:.2f} | {mrr:.2f} |")

    # ---- preguntas sin respuesta: puntaje del top-1 frente al promedio de las que sí tienen
    if unanswerable:
        lines += [
            "",
            f"Preguntas sin respuesta en el paper ({len(unanswerable)}): no cuentan para Hit@5. "
            "Puntaje del top-1 (consulta en inglés) frente al promedio de las preguntas con respuesta:",
            "",
            "| Método | top-1 sin respuesta | top-1 con respuesta (promedio) |",
            "|---|---|---|",
        ]
        for mode in MODES:
            none_scores = [r["top1_score"] for r in rows if r["lang"] == "en" and r["mode"] == mode and r["type"] == "none" and r["top1_score"] != ""]
            ok_scores = [r["top1_score"] for r in rows if r["lang"] == "en" and r["mode"] == mode and r["type"] != "none" and r["top1_score"] != ""]
            none_txt = ", ".join(f"{s:.3f}" for s in none_scores)
            lines.append(f"| {mode} | {none_txt} | {mean(ok_scores):.3f} |" if ok_scores else f"| {mode} | {none_txt} | - |")

    hits = stats_after["hits"] - stats_before["hits"]
    misses = stats_after["misses"] - stats_before["misses"]
    lines += [
        "",
        f"Latencia media por búsqueda: " + ", ".join(f"{m} {mean(t):.0f} ms" for m, t in timings.items()) + ".",
        f"Caché de embeddings de consultas (Redis) en esta corrida: {hits} aciertos, {misses} fallos.",
    ]
    report = "\n".join(lines)
    args.out_md.write_text(report + "\n", encoding="utf-8")
    print("\n" + report)
    print(f"\nDetalle: {args.out_csv}   Tabla: {args.out_md}")

    await retrieval.client.close()
    await cache.client.aclose()


if __name__ == "__main__":
    asyncio.run(main())
