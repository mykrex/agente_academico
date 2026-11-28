"""Recuperación sobre el índice de OpenSearch (ver docs/indice_opensearch.md).

- bm25(q, k):   búsqueda léxica (analizador english) sobre text, caption y section.
- knn(q, k):    búsqueda semántica con el embedding de la consulta (Qwen3-Embedding vía vLLM).
- hybrid(q, k): fusión RRF de los top-20 de cada una → top-k (la misma consulta para las dos).
- hybrid_mixed(query_en, question, k): la que usa el agente. BM25 recibe palabras clave en inglés
  (el índice usa el analizador english) y kNN la pregunta en el idioma del usuario (el embedding es
  multilingüe y traducir le quita precisión). Es la mejor configuración en data/eval_retrieval.md.

Todas las búsquedas excluyen por defecto la bibliografía y la portada.
"""

import asyncio
import hashlib
import json

import httpx
from opensearchpy import AsyncOpenSearch

from app import cache
from app.schemas import Chunk
from app.settings import settings

client = AsyncOpenSearch(hosts=[settings.opensearch_url])

CANDIDATES = 20  # top-N de cada método que entra a la fusión
RRF_K = 60  # constante de RRF (valor estándar de Cormack et al., 2009)
# Instrucción de consulta de Qwen3-Embedding (solo en la consulta, en inglés; los pasajes van sin prefijo).
QUERY_INSTRUCTION = "Given a question, retrieve passages from a scientific survey that answer the question"
EMBED_CACHE_PREFIX = "emb:"
EMBED_STATS_KEY = "stats:embed_cache"  # hash con hits / misses


async def ping() -> None:
    # ping() devuelve False en vez de lanzar una excepción cuando no hay conexión.
    if not await client.ping():
        raise ConnectionError("OpenSearch no responde")


# ---------------------------------------------------------------- filtros y resultados


def default_filters(include_references: bool = False, include_front_matter: bool = False) -> list[dict]:
    filters = []
    if not include_references:
        filters.append({"term": {"is_reference": False}})
    if not include_front_matter:
        filters.append({"term": {"is_front_matter": False}})
    return filters


def to_chunks(response: dict) -> list[Chunk]:
    fields = Chunk.model_fields.keys()
    return [
        Chunk(**{k: v for k, v in hit["_source"].items() if k in fields}, score=hit["_score"])
        for hit in response["hits"]["hits"]
    ]


# ---------------------------------------------------------------- embeddings de consultas (con caché)


async def embed_query(query: str) -> list[float]:
    """Embedding de la consulta con la instrucción de Qwen3. Caché en Redis por (modelo, consulta)."""
    text = f"Instruct: {QUERY_INSTRUCTION}\nQuery:{query}"
    key = EMBED_CACHE_PREFIX + hashlib.sha1(f"{settings.embed_model}|{text}".encode()).hexdigest()
    cached = await cache.client.get(key)
    if cached is not None:
        await cache.client.hincrby(EMBED_STATS_KEY, "hits", 1)
        return json.loads(cached)

    async with httpx.AsyncClient(timeout=30) as http:
        response = await http.post(
            f"{settings.embed_base_url}/embeddings", json={"model": settings.embed_model, "input": [text]}
        )
        response.raise_for_status()
    vector = response.json()["data"][0]["embedding"]
    await cache.client.set(key, json.dumps(vector), ex=settings.cache_ttl_seconds)
    await cache.client.hincrby(EMBED_STATS_KEY, "misses", 1)
    return vector


async def embed_cache_stats() -> dict:
    stats = await cache.client.hgetall(EMBED_STATS_KEY)
    hits, misses = int(stats.get("hits", 0)), int(stats.get("misses", 0))
    return {"hits": hits, "misses": misses, "hit_rate": hits / (hits + misses) if hits + misses else 0.0}


# ---------------------------------------------------------------- búsquedas


async def bm25(query: str, k: int = settings.top_k, **filter_options) -> list[Chunk]:
    body = {
        "size": k,
        "_source": {"excludes": ["embedding"]},
        "query": {
            "bool": {
                "must": {"multi_match": {"query": query, "fields": ["text", "caption^2", "section"]}},
                "filter": default_filters(**filter_options),
            }
        },
    }
    return to_chunks(await client.search(index=settings.opensearch_index, body=body))


async def knn(query: str, k: int = settings.top_k, **filter_options) -> list[Chunk]:
    vector = await embed_query(query)
    body = {
        "size": k,
        "_source": {"excludes": ["embedding"]},
        "query": {
            "knn": {
                # el filtro va dentro del knn (motor lucene): devuelve k vecinos que SÍ cumplen el filtro
                "embedding": {"vector": vector, "k": k, "filter": {"bool": {"filter": default_filters(**filter_options)}}}
            }
        },
    }
    return to_chunks(await client.search(index=settings.opensearch_index, body=body))


def rrf(rankings: list[list[Chunk]], k: int, rrf_k: int = RRF_K) -> list[Chunk]:
    """Reciprocal Rank Fusion: score(d) = Σ 1 / (rrf_k + rank_d) sobre cada lista (rank empieza en 1).

    Solo usa posiciones, no puntajes, así que no hay que normalizar BM25 (sin tope) contra coseno (0–1).
    """
    scores: dict[str, float] = {}
    chunks: dict[str, Chunk] = {}
    for ranking in rankings:
        for rank, chunk in enumerate(ranking, start=1):
            scores[chunk.id] = scores.get(chunk.id, 0.0) + 1.0 / (rrf_k + rank)
            chunks.setdefault(chunk.id, chunk)
    best = sorted(scores, key=scores.get, reverse=True)[:k]
    return [chunks[cid].model_copy(update={"score": scores[cid]}) for cid in best]


async def hybrid(query: str, k: int = settings.top_k, candidates: int = CANDIDATES, **filter_options) -> list[Chunk]:
    lexical, semantic = await asyncio.gather(
        bm25(query, candidates, **filter_options), knn(query, candidates, **filter_options)
    )
    return rrf([lexical, semantic], k)


async def hybrid_mixed(
    query_en: str, question: str, k: int = settings.top_k, candidates: int = CANDIDATES, **filter_options
) -> list[Chunk]:
    """RRF de BM25(query_en) y kNN(question): cada método recibe la consulta con la que mejor funciona."""
    lexical, semantic = await asyncio.gather(
        bm25(query_en, candidates, **filter_options), knn(question, candidates, **filter_options)
    )
    return rrf([lexical, semantic], k)


SEARCHES = {"bm25": bm25, "knn": knn, "hybrid": hybrid}


# ---------------------------------------------------------------- consulta en inglés

REWRITE_PROMPT = """Rewrite the user's question as a search query in English for retrieving passages from a scientific article written in English.
Translate it if needed. Keep the technical terms and acronyms. Mention a table or figure number only if the question contains one.
Do not add anything that is not in the question. Output only the query, with no quotes or explanations."""


async def rewrite_query(question: str) -> str:
    """Consulta de búsqueda en inglés con el LLM (nemotron-3-nano:4b, temperature=0, sin "thinking").

    Solo la usa la evaluación (scripts/eval_retrieval.py) para la parte BM25; en el agente, el LLM
    escribe las palabras clave en inglés como argumento query_en de search_paper.
    """
    async with httpx.AsyncClient(timeout=60) as http:
        response = await http.post(
            f"{settings.ollama_base_url.rstrip('/').removesuffix('/v1')}/api/chat",
            json={
                "model": settings.llm_model,
                "stream": False,
                "think": False,  # nemotron razona por default: más tokens y latencia, sin ganancia aquí
                "options": {"temperature": 0, "seed": 42},
                "messages": [{"role": "system", "content": REWRITE_PROMPT}, {"role": "user", "content": question}],
            },
        )
        response.raise_for_status()
    return " ".join(response.json()["message"]["content"].split()).strip('"')
