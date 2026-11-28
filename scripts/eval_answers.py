"""Evaluación de las respuestas del agente: rechazo, citas, LLM como juez y latencia.

Corre dentro de la imagen de la API (llama a http://api:8000/ask, a Redis y a Ollama):

    cd infra
    docker compose run --rm --no-deps -v ../scripts:/app/scripts:ro -v ../data:/app/data \
        api python scripts/eval_answers.py            # --judge-only reutiliza las respuestas guardadas

Fase 1 (agente): cada pregunta de data/eval_questions.jsonl, en orden y una a la vez, por POST /ask con
session_id null. Antes de cada una se borra su entrada de la caché de respuestas (cache_hit=false).
Fase 2 (juez): se descarga nemotron (keep_alive=0) y un modelo DISTINTO (qwen2.5vl:7b, solo texto,
temperature=0, salida con esquema JSON) califica cada respuesta. El juez solo ve la pregunta, la respuesta
esperada, la del agente y el texto de los chunks citados; nunca expected_section ni expected_page.

Métricas por pregunta:
  rechazo_correcto (type=none):  found_in_paper=false y la respuesta es exactamente "No está en el artículo.".
  cita_correcta (text/table/figure): alguna cita coincide con lo esperado (misma regla que eval_retrieval.py).
  veredicto (juez):    el juez parte expected_answer en hechos clave y marca cuáles dice la respuesta;
                       el código decide: todos y sin contradicción → correcta, algunos → parcial, ninguno → incorrecta.
  faithfulness (juez): el juez parte la respuesta en afirmaciones y marca cuáles están en el texto de los chunks
                       citados; el código decide: todas → sí, algunas → parcial, ninguna → no.
  latency_ms:          la que reporta /ask.
Salidas: data/eval_results.csv (una fila por pregunta) y data/eval_answers.md (tabla + resumen).
"""

import argparse
import asyncio
import csv
import json
import math
import re
import sys
from pathlib import Path
from statistics import mean

import httpx

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))  # /app → importa el paquete app

from app import cache  # noqa: E402
from app.settings import settings  # noqa: E402

API = "http://api:8000/ask"
NOT_FOUND = "No está en el artículo."
OLLAMA = settings.ollama_base_url.rstrip("/").removesuffix("/v1")
RAW_PATH = Path("data/eval_answers_raw.jsonl")  # respuestas de la fase 1 (para --judge-only)

CORRECTNESS_PROMPT = """You are grading an answer given by a question-answering system about a scientific article.

Question: {question}
Expected answer (reference): {expected}
System answer: {answer}

1. Split the EXPECTED answer into its key facts. Each item of a list is a separate fact.
2. For each key fact, decide if the system answer states it (same meaning, in any language or wording).
3. Decide if the system answer contradicts the expected answer or adds wrong items (e.g. lists elements that
   are not the expected ones).
Write the facts and the justification in Spanish; the justification is one sentence."""

FAITHFULNESS_PROMPT = """You are checking whether an answer is supported by the passages it cites.

Question: {question}
Answer: {answer}

Cited passages:
{passages}

1. Split the ANSWER into its factual claims (each item of a list is a separate claim). Restating the question
   is not a claim.
2. For each claim, decide if the cited passages state it. Ignore translation differences (the passages are in
   English, the answer may be in Spanish) and do not use outside knowledge.
Write the claims and the justification in Spanish; the justification is one sentence."""

CORRECTNESS_SCHEMA = {
    "type": "object",
    "properties": {
        "hechos": {"type": "array", "items": {"type": "object", "properties": {
            "hecho": {"type": "string"}, "presente": {"type": "boolean"}}, "required": ["hecho", "presente"]}},
        "contradice": {"type": "boolean"},
        "justificacion": {"type": "string"},
    },
    "required": ["hechos", "contradice", "justificacion"],
}
FAITHFULNESS_SCHEMA = {
    "type": "object",
    "properties": {
        "afirmaciones": {"type": "array", "items": {"type": "object", "properties": {
            "afirmacion": {"type": "string"}, "sustentada": {"type": "boolean"}}, "required": ["afirmacion", "sustentada"]}},
        "justificacion": {"type": "string"},
    },
    "required": ["afirmaciones", "justificacion"],
}


def correctness_verdict(data: dict) -> str:
    """El veredicto se calcula en código a partir de la lista de hechos (más estable que pedirlo directo)."""
    present = [f["presente"] for f in data["hechos"]]
    if not present or not any(present):
        return "incorrecta"
    if all(present) and not data["contradice"]:
        return "correcta"
    return "parcial"


def faithfulness_verdict(data: dict) -> str:
    supported = [c["sustentada"] for c in data["afirmaciones"]]
    if not supported:
        return "n/a"
    return "si" if all(supported) else ("parcial" if any(supported) else "no")


def checklist(items: list[dict], text_key: str, flag_key: str) -> str:
    return "; ".join(f"{'✓' if i[flag_key] else '✗'} {i[text_key]}" for i in items)


def load_jsonl(path: Path) -> list[dict]:
    return [json.loads(line) for line in path.read_text(encoding="utf-8").splitlines() if line.strip()]


def p95(values: list[float]) -> float:
    ordered = sorted(values)
    return ordered[max(math.ceil(0.95 * len(ordered)) - 1, 0)]


def short(text: str, n: int) -> str:
    text = " ".join((text or "").split()).replace("|", "/")
    return text if len(text) <= n else text[: n - 1] + "…"


def citation_ok(q: dict, citations: list[dict], chunks: dict[str, dict]) -> bool:
    """Misma regla que eval_retrieval.is_hit, aplicada a los chunks que cita el agente."""
    expected = q["expected_section"]
    for c in citations:
        chunk = chunks.get(c["chunk_id"], {})
        if q["type"] == "text" and expected in c["section"]:
            return True
        if q["type"] in ("table", "figure"):
            caption = chunk.get("caption") or ""
            if re.match(rf"{re.escape(expected)}\b", caption):
                return True
            if c["kind"] == q["type"] and c["page"] == q.get("expected_page"):
                return True
    return False


# ---------------------------------------------------------------- fase 1: el agente


async def run_agent(questions: list[dict]) -> list[dict]:
    results = []
    async with httpx.AsyncClient(timeout=300) as http:
        for q in questions:
            await cache.client.delete(cache.answer_key(q["question"]))
            response = await http.post(API, json={"question": q["question"], "session_id": None})
            if response.status_code == 200:
                data = response.json()
                row = {"id": q["id"], "answer": data["answer"], "latency_ms": data["latency_ms"],
                       "cache_hit": data["cache_hit"], "error": None}
            else:
                row = {"id": q["id"], "answer": None, "latency_ms": None, "cache_hit": False,
                       "error": f"HTTP {response.status_code}: {response.text[:200]}"}
            results.append(row)
            found = row["answer"]["found_in_paper"] if row["answer"] else None
            print(f"  {q['id']}: found={found} {row['latency_ms']} ms {row['error'] or ''}")
    return results


# ---------------------------------------------------------------- fase 2: el juez


async def unload(http: httpx.AsyncClient, model: str) -> None:
    await http.post(f"{OLLAMA}/api/generate", json={"model": model, "keep_alive": 0})


async def judge(http: httpx.AsyncClient, model: str, prompt: str, json_schema: dict) -> dict:
    response = await http.post(
        f"{OLLAMA}/api/chat",
        json={
            "model": model,
            "stream": False,
            "format": json_schema,  # Ollama fuerza el JSON con este esquema
            "options": {"temperature": 0, "seed": 42, "num_ctx": 8192},
            "messages": [{"role": "user", "content": prompt}],
        },
        timeout=300,
    )
    response.raise_for_status()
    return json.loads(response.json()["message"]["content"])


async def run_judge(questions: list[dict], answers: dict[str, dict], chunks: dict[str, dict], model: str) -> dict:
    verdicts = {}
    async with httpx.AsyncClient() as http:
        await unload(http, settings.llm_model)  # libera la RAM de nemotron antes de cargar el juez
        for q in questions:
            row = answers[q["id"]]
            if q["type"] == "none":
                continue  # para las preguntas sin respuesta basta rechazo_correcto
            if row["answer"] is None:
                verdicts[q["id"]] = ("incorrecta", "El agente no respondió (error).", "n/a", "Sin respuesta.")
                continue
            answer = row["answer"]["answer"]
            data = await judge(http, model, CORRECTNESS_PROMPT.format(
                question=q["question"], expected=q["expected_answer"], answer=answer), CORRECTNESS_SCHEMA)
            verdict = correctness_verdict(data)
            why = f"{' '.join(data['justificacion'].split())} [{checklist(data['hechos'], 'hecho', 'presente')}]"
            cited = [chunks[c["chunk_id"]] for c in row["answer"]["citations"] if c["chunk_id"] in chunks]
            if not cited:
                faith, faith_why = "n/a", "La respuesta no cita chunks."
            else:
                passages = "\n\n".join(f"[{i}] {c['text']}" for i, c in enumerate(cited, start=1))
                data = await judge(http, model, FAITHFULNESS_PROMPT.format(
                    question=q["question"], answer=answer, passages=passages), FAITHFULNESS_SCHEMA)
                faith = faithfulness_verdict(data)
                faith_why = f"{' '.join(data['justificacion'].split())} [{checklist(data['afirmaciones'], 'afirmacion', 'sustentada')}]"
            verdicts[q["id"]] = (verdict, why, faith, faith_why)
            print(f"  {q['id']}: {verdict} / faithfulness {faith}")
        await unload(http, model)
    return verdicts


# ---------------------------------------------------------------- main


async def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("--questions", default="data/eval_questions.jsonl", type=Path)
    parser.add_argument("--judge-model", default="qwen2.5vl:7b")
    parser.add_argument("--judge-only", action="store_true", help="reutiliza data/eval_answers_raw.jsonl")
    args = parser.parse_args()

    questions = load_jsonl(args.questions)
    chunks = {c["id"]: c for c in load_jsonl(Path("data/chunks.jsonl"))}

    if args.judge_only:
        raw = load_jsonl(RAW_PATH)
    else:
        print(f"[1/2] agente: {len(questions)} preguntas por POST /ask")
        raw = await run_agent(questions)
        RAW_PATH.write_text("".join(json.dumps(r, ensure_ascii=False) + "\n" for r in raw), encoding="utf-8")
    answers = {r["id"]: r for r in raw}
    await cache.client.aclose()

    print(f"[2/2] juez: {args.judge_model}")
    verdicts = await run_judge(questions, answers, chunks, args.judge_model)

    rows = []
    for q in questions:
        r = answers[q["id"]]
        a = r["answer"] or {}
        citations = a.get("citations", [])
        verdict, why, faith, faith_why = verdicts.get(q["id"], ("", "", "", ""))
        rows.append({
            "id": q["id"], "type": q["type"], "question": q["question"], "expected_answer": q["expected_answer"],
            "answer": a.get("answer", ""), "found_in_paper": a.get("found_in_paper", ""),
            "citations": " | ".join(f"{c['chunk_id']} {c['kind']} p{c['page']} {c['section']}" for c in citations),
            "cita_correcta": citation_ok(q, citations, chunks) if q["type"] != "none" else "",
            "rechazo_correcto": (a.get("found_in_paper") is False and a.get("answer") == NOT_FOUND) if q["type"] == "none" else "",
            "veredicto": verdict, "veredicto_justificacion": why,
            "faithfulness": faith, "faithfulness_justificacion": faith_why,
            "latency_ms": r["latency_ms"] if r["latency_ms"] is not None else "", "cache_hit": r["cache_hit"],
            "error": r["error"] or "", "judge_model": args.judge_model,
        })

    with Path("data/eval_results.csv").open("w", newline="", encoding="utf-8") as f:
        writer = csv.DictWriter(f, fieldnames=rows[0].keys())
        writer.writeheader()
        writer.writerows(rows)

    answerable = [r for r in rows if r["type"] != "none"]
    unanswerable = [r for r in rows if r["type"] == "none"]
    latencies = [r["latency_ms"] for r in rows if r["latency_ms"] != ""]
    count = lambda rs, key, value: sum(1 for r in rs if r[key] == value)  # noqa: E731
    faith_rated = [r for r in answerable if r["faithfulness"] in ("si", "parcial", "no")]
    lines = [
        f"Evaluación de las respuestas del agente ({len(rows)} preguntas de {args.questions.name}; "
        f"juez: {args.judge_model}, distinto del generador {settings.llm_model}).",
        "",
        "| Métrica | Resultado |",
        "|---|---|",
        f"| Respuestas correctas (juez) | {count(answerable, 'veredicto', 'correcta')} / {len(answerable)} |",
        f"| Respuestas parciales (juez) | {count(answerable, 'veredicto', 'parcial')} / {len(answerable)} |",
        f"| Respuestas incorrectas (juez) | {count(answerable, 'veredicto', 'incorrecta')} / {len(answerable)} |",
        f"| Citas correctas (sección / tabla / figura esperada) | {count(answerable, 'cita_correcta', True)} / {len(answerable)} |",
        f"| Rechazos correctos (\"{NOT_FOUND}\") | {count(unanswerable, 'rechazo_correcto', True)} / {len(unanswerable)} |",
        f"| Faithfulness: sí / parcial / no (sobre {len(faith_rated)} respuestas con citas) | "
        f"{count(faith_rated, 'faithfulness', 'si')} / {count(faith_rated, 'faithfulness', 'parcial')} / {count(faith_rated, 'faithfulness', 'no')} |",
        f"| Latencia promedio / p95 (sin caché) | {mean(latencies) / 1000:.1f} s / {p95(latencies) / 1000:.1f} s |",
        f"| Errores | {sum(1 for r in rows if r['error'])} |",
        "",
        "| id | Tipo | Pregunta | Respuesta | Cita correcta | Juez | Faithfulness | Latencia |",
        "|---|---|---|---|---|---|---|---|",
    ]
    for r in rows:
        cita = "—" if r["type"] == "none" else ("sí" if r["cita_correcta"] else "no")
        juez = ("rechazo correcto" if r["rechazo_correcto"] else "rechazo incorrecto") if r["type"] == "none" else r["veredicto"]
        latency = f"{r['latency_ms'] / 1000:.1f} s" if r["latency_ms"] != "" else "error"
        lines.append(
            f"| {r['id']} | {r['type']} | {short(r['question'], 70)} | {short(r['answer'] or r['error'], 90)} | "
            f"{cita} | {juez} | {r['faithfulness'] or '—'} | {latency} |"
        )
    lines += ["", "Justificaciones del juez (respuesta esperada → veredicto):", ""]
    for r in answerable:
        lines.append(f"- **{r['id']}** ({r['veredicto']}): {r['veredicto_justificacion']} "
                     f"Faithfulness {r['faithfulness']}: {r['faithfulness_justificacion']}")
    report = "\n".join(lines)
    Path("data/eval_answers.md").write_text(report + "\n", encoding="utf-8")
    print("\n" + report)


if __name__ == "__main__":
    asyncio.run(main())
