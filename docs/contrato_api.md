# Contrato de la API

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
    "answer": "No está en el artículo.",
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
- Errores: `422` si el request no es válido, `429` si se excede el rate limit (`RATE_LIMIT_PER_MINUTE` por IP) y `500` si falla el agente (timeout, Ollama caído, salida inválida). El cuerpo sigue el formato de FastAPI: `{"detail": "..."}`.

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

## `/admin` (header `X-Admin-Token`)

Los dos endpoints leen de PostgreSQL (tabla `runs`, más `conversations` para el conteo) y exigen el header
`X-Admin-Token` con el valor de `ADMIN_TOKEN` del `.env`. Si falta o no coincide: **`401`**
`{"detail": "Token de administrador inválido o faltante."}`. Fechas en ISO 8601 (`2026-11-28T16:00:00Z`).
Parámetros mal formados (fecha inválida, `limit` fuera de rango) → `422`.

### `GET /admin/stats?from=ISO&to=ISO`

- `from`, `to` (opcionales): rango de `created_at` (`from` inclusivo, `to` exclusivo). Sin rango, los totales
  son de todas las corridas y `activity` cubre las últimas 24 h.

Response (`Stats`):

```json
{
  "total_runs": 78,
  "total_conversations": 72,
  "input_tokens": 189410,
  "output_tokens": 23594,
  "avg_latency_ms": 11488.99,
  "p95_latency_ms": 18681.35,
  "avg_retrieval_ms": 255.37,
  "avg_llm_ms": 14924.37,
  "cache_hit_rate": 0.2436,
  "error_count": 4,
  "by_model": [
    { "model": "nemotron-3-nano:4b", "runs": 78, "input_tokens": 189410, "output_tokens": 23594 }
  ],
  "activity": [
    { "hour": "2026-11-28T16:00:00Z", "runs": 40 },
    { "hour": "2026-11-28T17:00:00Z", "runs": 38 }
  ]
}
```

| Campo | Cálculo |
|---|---|
| `total_runs` | Corridas de `/ask` en el rango, incluidas las que fallaron y los cache hits. |
| `total_conversations` | Conversaciones creadas en el rango. |
| `input_tokens`, `output_tokens` | Suma de tokens del LLM (los cache hits suman 0). |
| `avg_latency_ms`, `p95_latency_ms` | Promedio y percentil 95 (`percentile_cont(0.95)`) de la latencia total de `/ask`. |
| `avg_retrieval_ms`, `avg_llm_ms` | Promedio por etapa; excluye los cache hits (no corren el agente). |
| `cache_hit_rate` | Fracción de corridas servidas desde la caché de Redis (0..1). |
| `error_count` | Corridas con `error` no nulo. |
| `by_model` | Corridas y tokens por modelo, de mayor a menor uso. |
| `activity` | Corridas por hora, incluidas las horas en 0, ordenadas por hora. |

Sin datos en el rango, los números valen `0` y `by_model` es `[]`.

### `GET /admin/runs?limit=50&errors_only=false&model=...&from=ISO&to=ISO`

- `limit`: 1–500, por defecto 50.
- `errors_only`: `true` devuelve solo las corridas con error. Por defecto `false`.
- `model`: filtra por nombre exacto del modelo (`nemotron-3-nano:4b`).
- `from`, `to`: rango de `created_at`, igual que en `/admin/stats`.

Response: lista de `Run`, de la más reciente a la más antigua.

```json
[
  {
    "id": "33dcec7f-1787-4508-8cf8-ac1ff62a8875",
    "created_at": "2026-11-28T17:20:04.512Z",
    "conversation_id": "a955f1ce-7dbc-41bd-98ee-e1373c24df78",
    "question": "¿Qué ventaja ofrece, frente a TCP y UDP, ...?",
    "answer": "Ofrece la capacidad de multi-homing y rutas redundantes, ...",
    "found_in_paper": true,
    "input_tokens": 2504,
    "output_tokens": 503,
    "latency_ms": 11144,
    "retrieval_ms": 212,
    "llm_ms": 10890,
    "cache_hit": false,
    "model": "nemotron-3-nano:4b",
    "error": null
  }
]
```

- `answer` y `found_in_paper` son `null` en las corridas que fallaron; entonces `error` trae el mensaje.
- Los números faltantes (por ejemplo `retrieval_ms` en un cache hit) se devuelven como `0`.

### Tipos para TypeScript

```ts
interface ModelUsage { model: string; runs: number; input_tokens: number; output_tokens: number; }
interface ActivityPoint { hour: string; runs: number; } // ISO
interface Stats {
  total_runs: number; total_conversations: number;
  input_tokens: number; output_tokens: number;
  avg_latency_ms: number; p95_latency_ms: number;
  avg_retrieval_ms: number; avg_llm_ms: number;
  cache_hit_rate: number; error_count: number;
  by_model: ModelUsage[]; activity: ActivityPoint[];
}
interface Run {
  id: string; created_at: string; conversation_id: string | null;
  question: string; answer: string | null; found_in_paper: boolean | null;
  input_tokens: number; output_tokens: number;
  latency_ms: number; retrieval_ms: number; llm_ms: number;
  cache_hit: boolean; model: string; error: string | null;
}
interface RunFilters { limit?: number; errors_only?: boolean; model?: string; from?: string; to?: string; }
```
