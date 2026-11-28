# Índice de OpenSearch

Lo crea la ingesta (`ingest/ingest.py`, función `index_body()`). Lo usan la recuperación y el agente.

- **Nombre:** `paper_chunks` (variable `OPENSEARCH_INDEX`).
- **Un documento por chunk.** `_id` es el `id` del chunk.
- **Copia para inspeccionar:** `data/chunks.jsonl` (los mismos campos, sin `embedding`).
- **Reindexar:** `FORCE_REINGEST=true docker compose run --rm ingest`, o cambiar `FORCE_REINGEST` en `.env` y luego regresarlo a `false`.

## Mapping

```json
{
  "settings": {
    "index": { "knn": true, "number_of_shards": 1, "number_of_replicas": 0 }
  },
  "mappings": {
    "properties": {
      "id": { "type": "keyword" },
      "text": { "type": "text", "analyzer": "english" },
      "section": {
        "type": "text",
        "analyzer": "english",
        "fields": { "raw": { "type": "keyword" } }
      },
      "page": { "type": "integer" },
      "kind": { "type": "keyword" },
      "caption": { "type": "text", "analyzer": "english" },
      "tokens": { "type": "integer" },
      "is_reference": { "type": "boolean" },
      "is_front_matter": { "type": "boolean" },
      "embedding": {
        "type": "knn_vector",
        "dimension": 1024,
        "method": {
          "name": "hnsw",
          "space_type": "cosinesimil",
          "engine": "lucene",
          "parameters": { "m": 16, "ef_construction": 100 }
        }
      }
    }
  }
}
```

| Campo             | Contenido                                                                                                                                                                                                                                                            |
| ----------------- | -------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------- |
| `id`              | `c-` + 12 caracteres de sha1(kind, page, texto), o del pie en las figuras. Es determinístico: con el mismo PDF salen los mismos ids, así que la evaluación es reproducible.                                                                                          |
| `text`            | Texto del chunk. En las tablas: pie + tabla en markdown compacto (`\| a \| b \|`, separador `\|---\|`). En las figuras: pie + descripción de qwen2.5vl:7b. Los links markdown se dejan sin URL.                                                                      |
| `section`         | Ruta de encabezados, por ejemplo `3. Results / 3.1. Approach 1: landmark-based analysis`. Se arma con la numeración y no con el orden de lectura. Si no hay encabezado, vale `Front matter`. Para agrupar o filtrar por sección exacta se usa `section.raw`.         |
| `page`            | Página donde empieza el chunk (empieza en 1).                                                                                                                                                                                                                        |
| `kind`            | `text`, `table` o `figure`.                                                                                                                                                                                                                                          |
| `caption`         | Pie de la tabla o figura. `null` en los chunks de texto.                                                                                                                                                                                                             |
| `tokens`          | Tokens de `section + "\n" + text`, contados con el tokenizer de Qwen3-Embedding. El tope es 512.                                                                                                                                                                     |
| `is_reference`    | `true` en la bibliografía. Sirve para excluirla o bajarle el peso en la búsqueda.                                                                                                                                                                                    |
| `is_front_matter` | `true` en la portada: nombre de la revista, título con autores y afiliaciones, "Article info" (fechas y keywords). Son los encabezados sin número antes del primer encabezado numerado; el Abstract **no** cuenta como portada. Se filtra igual que las referencias. |
| `embedding`       | Vector de 1024 dimensiones de `Qwen/Qwen3-Embedding-0.6B` (servido por vLLM), ya normalizado.                                                                                                                                                                        |

`text` y `caption` tienen el contrato `Chunk` de [backend/app/schemas.py](../backend/app/schemas.py). `tokens`, `is_reference` e `is_front_matter` son metadatos extra del índice.

**Por qué estas decisiones:**

- **`lucene`:** soporta `cosinesimil` y filtrado eficiente dentro del k-NN, por ejemplo `is_reference=false` e `is_front_matter=false`.
- **Analizador `english`:** el paper está en inglés, y el stemming ayuda a BM25.

## Cómo se embebe

|                                    | Texto que se manda a `/v1/embeddings`                                                                                 |
| ---------------------------------- | --------------------------------------------------------------------------------------------------------------------- |
| Pasaje (lo hace la ingesta)        | `"{section}\n{text}"`, **sin** prefijo                                                                                |
| Consulta (lo hace la recuperación) | `"Instruct: Given a question, retrieve passages from a scientific survey that answer the question\nQuery:{pregunta}"` |

Así lo indica la model card de Qwen3-Embedding: la instrucción solo va en la consulta y en inglés. Omitirla baja la calidad de recuperación entre 1 y 5 %.

## Consultas de ejemplo

BM25:

```json
POST paper_chunks/_search
{
  "size": 20,
  "query": {
    "bool": {
      "must": { "multi_match": { "query": "feature importance random forest", "fields": ["text", "caption^2", "section"] } },
      "filter": [
        { "term": { "is_reference": false } },
        { "term": { "is_front_matter": false } }
      ]
    }
  }
}
```

k-NN, con el vector de la consulta (con instrucción):

```json
POST paper_chunks/_search
{
  "size": 20,
  "query": {
    "knn": {
      "embedding": {
        "vector": [0.01, -0.03, "... 1024 valores ..."],
        "k": 20,
        "filter": {
          "bool": {
            "filter": [
              { "term": { "is_reference": false } },
              { "term": { "is_front_matter": false } }
            ]
          }
        }
      }
    }
  }
}
```

La búsqueda que usa el agente es `hybrid_mixed` (`backend/app/retrieval.py`): BM25 con palabras clave en inglés + k-NN con la pregunta en el idioma del usuario, fusionados con RRF (k=60) sobre los dos top-20 → top-5. Es la mejor configuración en `data/eval_retrieval.md`.
