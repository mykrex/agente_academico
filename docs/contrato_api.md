# Contrato de la API (Bloque 0)

La fuente de verdad es [`backend/app/schemas.py`](../backend/app/schemas.py). Si algo cambia, se avisa al equipo.
El frontend llama a la API por el proxy de nginx: `POST /api/ask` → `api:8000/ask`.

## `POST /ask`

Request (`AskRequest`):

```json
{
  "question": "¿Qué métricas de evaluación compara el survey?",
  "session_id": null
}
```

- `question`: texto, de 1 a 2000 caracteres.
- `session_id`: UUID o `null`. En el primer turno se manda `null`; la API crea la conversación y devuelve su `session_id`, que el frontend reenvía en los turnos siguientes.

Response (`AskResponse`), caso con evidencia:

```json
{
  "answer": {
    "answer": "El survey compara BLEU, ROUGE y BERTScore (Tabla 3).",
    "citations": [
      {
        "section": "4 Evaluation / 4.2 Metrics",
        "page": 7,
        "chunk_id": "c-0042",
        "kind": "text"
      },
      {
        "section": "4 Evaluation / 4.2 Metrics",
        "page": 8,
        "chunk_id": "c-0045",
        "kind": "table"
      }
    ],
    "found_in_paper": true
  },
  "session_id": "3f2b6c1e-9a4d-4e8b-8f0a-2c7d5e1b9a10",
  "latency_ms": 2840,
  "cache_hit": false,
  "run_id": "b7e1d2c3-4f5a-4b6c-9d8e-0f1a2b3c4d5e"
}
```

Caso sin evidencia (pregunta fuera del paper):

```json
{
  "answer": {
    "answer": "No se encuentra en el artículo.",
    "citations": [],
    "found_in_paper": false
  },
  "session_id": "3f2b6c1e-9a4d-4e8b-8f0a-2c7d5e1b9a10",
  "latency_ms": 1910,
  "cache_hit": false,
  "run_id": "c1d2e3f4-a5b6-4c7d-8e9f-0a1b2c3d4e5f"
}
```

- `kind` de una cita: `"text" | "table" | "figure"`.
- `page` empieza en 1.
- Errores: `422` si el request no es válido, `429` si se excede el rate limit y `5xx` si falla el modelo. El cuerpo sigue el formato de FastAPI: `{"detail": "..."}`.

## Tipos para TypeScript

```ts
type ChunkKind = "text" | "table" | "figure";
interface Citation {
  section: string;
  page: number;
  chunk_id: string;
  kind: ChunkKind;
}
interface Answer {
  answer: string;
  citations: Citation[];
  found_in_paper: boolean;
}
interface AskRequest {
  question: string;
  session_id?: string | null;
}
interface AskResponse {
  answer: Answer;
  session_id: string;
  latency_ms: number;
  cache_hit: boolean;
  run_id: string;
}
```

Los endpoints de `/admin` (`/admin/stats`, `/admin/runs`, con el header `X-Admin-Token`) se documentan en el Bloque 5.
