"""Evaluación de la recuperación: Hit@1/3/5 y MRR@5 de bm25 / knn / hybrid, con la pregunta original
(español) y con la consulta reescrita en inglés por el LLM, más hybrid_mixed (la del agente: BM25 con
la consulta en inglés + kNN con la pregunta original).

Corre dentro de la imagen de la API (usa backend/app/retrieval.py, OpenSearch, Redis, vLLM y Ollama):

    cd infra
    docker compose run --rm --no-deps -v ../scripts:/app/scripts:ro -v ../data:/app/data \
        api python scripts/eval_retrieval.py            # --questions otro.jsonl para usar otro archivo

Entrada (una pregunta por línea, por defecto data/eval_questions.jsonl):
    {id, type: text|table|figure|none, question, expected_section, expected_page, expected_answer}
Acierto = un chunk del top-k que coincide con lo esperado:
    text:          la section del chunk contiene expected_section ("3.2.1. MQTT").
    table/figure:  el caption empieza con expected_section ("Table 8", "Fig. 3"),
                   o el chunk es de ese kind y está en expected_page.
    none:          no cuenta para los Hit@k; se reporta aparte (puntaje del top-1).
Acuerdo entre métodos (por pregunta e idioma, a Hit@1 y a Hit@5): aciertan los dos, solo BM25,
solo kNN o ninguno, y si la híbrida recupera los casos en que falla uno de los dos.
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

K = 5  # se recuperan 5 chunks (top-k del agente)
CUTOFFS = [1, 3, 5]  # Hit@1/3/5: con pocos chunks buscables Hit@5 se satura y no distingue métodos
CUTOFFS_AGREEMENT = [1, 5]
MODES = ["bm25", "knn", "hybrid"]
MIXED = "hybrid_mixed"  # la que usa el agente (retrieval.hybrid_mixed)
LANGS = {"es": "pregunta original (es)", "en": "consulta traducida (en)"}
AGREEMENT_CATEGORIES = ["los dos", "solo bm25", "solo knn", "ninguno"]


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


def hit(rank, cutoff: int) -> bool:
    """rank = posición del primer acierto (1..K) o 0 si no hay."""
    return bool(rank) and rank <= cutoff


def agreement_category(bm25_hit: bool, knn_hit: bool) -> str:
    return {(True, True): "los dos", (True, False): "solo bm25", (False, True): "solo knn"}.get((bm25_hit, knn_hit), "ninguno")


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

    rows, timings = [], {m: [] for m in [*MODES, MIXED]}

    def add_row(q, lang, mode, query, chunks):
        rank = next((i for i, c in enumerate(chunks, start=1) if is_hit(c, q)), 0) if q["type"] != "none" else ""
        rows.append({
            "id": q["id"], "type": q["type"], "lang": lang, "mode": mode, "query": query,
            "expected_section": q["expected_section"], "expected_page": q.get("expected_page"),
            "hit_rank": rank, "top1_score": round(chunks[0].score, 4) if chunks else "",
            "top5": " | ".join(describe(c) for c in chunks),
        })

    for q in questions:
        for lang in LANGS:
            query = q["question"] if lang == "es" else queries_en[q["question"]]
            for mode in MODES:
                start = time.perf_counter()
                chunks = await retrieval.SEARCHES[mode](query, K)
                timings[mode].append((time.perf_counter() - start) * 1000)
                add_row(q, lang, mode, query, chunks)
        # la configuración del agente: BM25 con la consulta en inglés + kNN con la pregunta original
        start = time.perf_counter()
        chunks = await retrieval.hybrid_mixed(queries_en[q["question"]], q["question"], K)
        timings[MIXED].append((time.perf_counter() - start) * 1000)
        add_row(q, "mixed", MIXED, f"bm25: {queries_en[q['question']]} | knn: {q['question']}", chunks)
    stats_after = await retrieval.embed_cache_stats()

    # ---- acuerdo BM25 / kNN por pregunta e idioma (se agrega a cada fila del CSV)
    rank_of = {(r["id"], r["lang"], r["mode"]): r["hit_rank"] for r in rows}
    agreement = {}  # (id, lang, cutoff) → categoría
    for q in answerable:
        for lang in LANGS:
            for cutoff in CUTOFFS_AGREEMENT:
                agreement[q["id"], lang, cutoff] = agreement_category(
                    hit(rank_of[q["id"], lang, "bm25"], cutoff), hit(rank_of[q["id"], lang, "knn"], cutoff)
                )
    for r in rows:
        for cutoff in CUTOFFS_AGREEMENT:
            r[f"agreement_at{cutoff}"] = agreement.get((r["id"], r["lang"], cutoff), "")

    args.out_csv.parent.mkdir(parents=True, exist_ok=True)
    with args.out_csv.open("w", newline="", encoding="utf-8") as f:
        writer = csv.DictWriter(f, fieldnames=rows[0].keys())
        writer.writeheader()
        writer.writerows(rows)

    # ---- tabla principal (solo preguntas con respuesta)
    lines = [
        f"Recuperación sobre {len(answerable)} preguntas con respuesta ({args.questions.name}): "
        + ", ".join(f"{t} {sum(q['type'] == t for q in answerable)}" for t in ("text", "table", "figure"))
        + f". Híbrida = RRF (k={retrieval.RRF_K}) sobre el top-{retrieval.CANDIDATES} de cada método.",
        "",
        "| Método | Consulta | " + " | ".join(f"Hit@{c}" for c in CUTOFFS) + f" | MRR@{K} |",
        "|---|---|" + "---|" * (len(CUTOFFS) + 1),
    ]
    for lang, lang_label in LANGS.items():
        for mode in MODES:
            ranks = [rank_of[q["id"], lang, mode] for q in answerable]
            hits_at = " | ".join(f"{mean(hit(r, c) for r in ranks):.2f}" for c in CUTOFFS)
            mrr = mean(1.0 / r if r else 0.0 for r in ranks)
            lines.append(f"| {mode} | {lang_label} | {hits_at} | {mrr:.2f} |")
    ranks = [rank_of[q["id"], "mixed", MIXED] for q in answerable]
    hits_at = " | ".join(f"{mean(hit(r, c) for r in ranks):.2f}" for c in CUTOFFS)
    mrr = mean(1.0 / r if r else 0.0 for r in ranks)
    lines.append(f"| **{MIXED}** (agente) | BM25: traducida (en) + kNN: original (es) | {hits_at} | {mrr:.2f} |")

    # ---- acuerdo entre métodos y qué hace la híbrida en cada caso
    lines += [
        "",
        "Acuerdo entre BM25 y kNN por pregunta, y aciertos de la híbrida en cada grupo (aciertos / preguntas del grupo):",
        "",
        "| Consulta | Corte | Los dos | Solo BM25 | Solo kNN | Ninguno |",
        "|---|---|---|---|---|---|",
    ]
    for lang, lang_label in LANGS.items():
        for cutoff in CUTOFFS_AGREEMENT:
            cells = []
            for category in AGREEMENT_CATEGORIES:
                group = [q["id"] for q in answerable if agreement[q["id"], lang, cutoff] == category]
                hybrid_ok = sum(hit(rank_of[qid, lang, "hybrid"], cutoff) for qid in group)
                cells.append(f"{len(group)} (híbrida {hybrid_ok}/{len(group)})" if group else "0")
            lines.append(f"| {lang_label} | Hit@{cutoff} | " + " | ".join(cells) + " |")

    # ---- detalle por pregunta: posición del primer acierto (– = fuera del top-5)
    lines += [
        "",
        f"Posición del primer chunk correcto en el top-{K} (– = no aparece):",
        "",
        "| Pregunta | Tipo | Esperado | " + " | ".join(f"{m} {lang}" for lang in LANGS for m in MODES) + f" | {MIXED} |",
        "|---|---|---|" + "---|" * (len(LANGS) * len(MODES) + 1),
    ]
    for q in answerable:
        cells = [str(rank_of[q["id"], lang, m] or "–") for lang in LANGS for m in MODES]
        cells.append(str(rank_of[q["id"], "mixed", MIXED] or "–"))
        lines.append(f"| {q['id']} | {q['type']} | {q['expected_section'][:40]} | " + " | ".join(cells) + " |")

    # ---- preguntas sin respuesta: puntaje del top-1 frente a las que sí tienen
    if unanswerable:
        lines += [
            "",
            f"Preguntas sin respuesta en el paper ({len(unanswerable)}): no cuentan para los Hit@k. "
            "Puntaje del top-1 con la consulta en inglés (mín.–máx. y promedio):",
            "",
            "| Método | Sin respuesta | Con respuesta |",
            "|---|---|---|",
        ]
        for mode in MODES:
            cols = []
            for group in (unanswerable, answerable):
                ids = {q["id"] for q in group}
                scores = [r["top1_score"] for r in rows if r["lang"] == "en" and r["mode"] == mode and r["id"] in ids and r["top1_score"] != ""]
                cols.append(f"{min(scores):.3f}–{max(scores):.3f} (prom. {mean(scores):.3f})" if scores else "-")
            lines.append(f"| {mode} | {cols[0]} | {cols[1]} |")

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
