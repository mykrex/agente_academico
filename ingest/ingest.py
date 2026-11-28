"""Ingesta one-shot: Docling → VLM (figuras) → embeddings → OpenSearch.

Corre una vez al hacer `docker compose up` y termina. Si el índice ya existe, se la salta.
solo el esqueleto (la lógica de cada etapa llega en el Bloque 3).
"""

import os

from opensearchpy import OpenSearch


def main() -> None:
    client = OpenSearch(hosts=[os.environ["OPENSEARCH_URL"]])
    index = os.environ.get("OPENSEARCH_INDEX", "paper_chunks")

    if client.indices.exists(index=index):
        print(f"El índice '{index}' ya existe: se salta la ingesta.")
        return

    print("Ingesta pendiente (Bloque 3): parse → figures → embed → index.")


if __name__ == "__main__":
    main()
