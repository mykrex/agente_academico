"""OpenSearch: búsqueda BM25, k-NN e híbrida (se implementa en el Bloque 4)."""

from opensearchpy import AsyncOpenSearch

from app.settings import settings

client = AsyncOpenSearch(hosts=[settings.opensearch_url])


async def ping() -> None:
    # ping() devuelve False en vez de lanzar una excepción cuando no hay conexión.
    if not await client.ping():
        raise ConnectionError("OpenSearch no responde")
