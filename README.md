# Agente Académico RAG — Survey de seguridad en IoT

Agente que responde preguntas **solo** sobre un artículo científico (un survey de una revista Q1), citando
la sección y la página de donde sale cada respuesta y rechazando lo que el artículo no dice. Todo corre en
local: los modelos en la Mac (GPU Metal) y el resto en Docker con un solo `docker compose up`.

**Integrantes:** (Maria Quetzalli Ramirez Martinez) · (Diego Castro Flores)

## Reproducir

[Instalación reproducible](#12-instalación-reproducible)

## Criterios

| Criterio                                                                                  | Dónde está la evidencia                                                           |
| ----------------------------------------------------------------------------------------- | --------------------------------------------------------------------------------- |
| Survey Q1 con evidencia; Docling conserva secciones, tablas, figuras y referencias        | [Paper](#2-paper), [Ingesta](#5-ingesta-con-docling)                              |
| Embeddings de HF en OpenSearch k-NN; búsqueda híbrida + evidencia de que mejora           | [Recuperación](#6-recuperación)                                                   |
| Pydantic AI con tools, salida tipada, errores; vLLM y Ollama justificados por el hardware | [Hardware y modelos](#4-hardware-y-modelos), [Agente](#7-agente)                  |
| Citas de sección/página, rechazo sin evidencia, evaluación con ≥ 15 preguntas             | [Evaluación de respuestas](#8-evaluación-de-respuestas)                           |
| React: carga, errores, citas, historial                                                   | [Interfaz React](#11-interfaz-react)                                              |
| /admin desde PostgreSQL, protegido, con métricas, filtros y gráficas                      | [Panel /admin](#10-panel-admin)                                                   |
| Esquema normalizado y documentado; Redis justificado y efecto medido                      | [Persistencia y caché](#9-persistencia-y-caché)                                   |
| Un solo `docker compose up`, healthchecks, volúmenes, `.env` sin credenciales, ngrok      | [Instalación](#12-instalación-reproducible), [Docker y ngrok](#13-docker-y-ngrok) |
| README, commits de ambos, demo                                                            | Este archivo, [Contribuciones](#16-contribuciones)                                |
| Extras: Qwen2.5-VL para figuras, LLM como juez                                            | [Extra](#14-extra)                                                                |

---

## 1. Resumen

- **Pregunta → respuesta con citas.** El usuario escribe en español (o en inglés). Un agente de
  Pydantic AI con `nemotron-3-nano:4b` llama a la tool `search_paper`, que hace una búsqueda híbrida
  (BM25 + k-NN) en OpenSearch, y responde **solo** con los fragmentos recuperados, citando sección y página.
  Si el artículo no lo dice, responde exactamente **"No está en el artículo."**.
- **Ingesta con Docling:** el PDF se convierte en 109 chunks con sección y página; las tablas van en
  markdown y las figuras se describen con Qwen2.5-VL.
- **Resultados** (20 preguntas de evaluación): 14/16 respuestas correctas y 1 parcial según el juez,
  16/16 citas correctas, 4/4 rechazos correctos y 12.8 s de latencia promedio sin caché (6.3 ms con caché).
- **Operación:** el historial de conversación y la caché viven en Redis; las métricas de cada corrida,
  en PostgreSQL, y se ven en el panel `/admin`.

## 2. Paper

|                    |                                                                                                                           |
| ------------------ | ------------------------------------------------------------------------------------------------------------------------- |
| **Título**         | Survey on IoT security: Challenges and solution using machine learning, artificial intelligence and blockchain technology |
| **Autores**        | Bhabendu Kumar Mohanta, Debasish Jena, Utkalika Satapathy, Srikanta Patnaik                                               |
| **Revista**        | _Internet of Things_ (Elsevier), vol. 11, art. 100227, septiembre de 2020. Tipo de documento: Review                      |
| **DOI**            | [10.1016/j.iot.2020.100227](https://doi.org/10.1016/j.iot.2020.100227)                                                    |
| **Web of Science** | [WOS:000695695100034](https://www.webofscience.com/wos/woscc/full-record/WOS:000695695100034)                             |

**Evidencia Q1** (Web of Science, Journal Citation Reports 2025): Journal Impact Factor **7.1** (2025 y a 5 años);
**Q1** en sus tres categorías JCR (SCIE):

| Categoría JCR                         | Rank   | Cuartil |
| ------------------------------------- | ------ | ------- |
| Computer Science, Information Systems | 31/267 | Q1      |
| Engineering, Electrical & Electronic  | 44/370 | Q1      |
| Telecommunications                    | 18/127 | Q1      |

<img src="docs/evidencia_q1.png" alt="Evidencia de cuartil 1 (JCR 2025, Web of Science)" width="100%">

Complementaria: evolución del SJR de la revista 2021–2025 en [docs/evidencia_sjr.png](docs/evidencia_sjr.png).

**El PDF no está en el repositorio** porque el artículo no es de acceso abierto. Para correr el proyecto:
descárgalo desde el DOI (con acceso institucional) y guárdalo como **`data/paper.pdf`**
(está en `.gitignore`).

## 3. Arquitectura

```mermaid
flowchart LR
    U([Usuario]) -->|HTTPS| NG[ngrok]
    U -->|localhost:8080| FE
    subgraph Docker["Docker Compose"]
        NG --> FE["frontend<br/>nginx: SPA React<br/>+ proxy /api → api:8000"]
        FE --> API["api<br/>FastAPI + agente Pydantic AI"]
        API --> PG[("PostgreSQL<br/>conversations · messages · runs")]
        API --> RD[("Redis<br/>caché · sesiones · rate limit")]
        API --> OS[("OpenSearch<br/>paper_chunks<br/>BM25 + k-NN")]
        IN["ingest (one-shot)<br/>Docling → VLM → embeddings"] --> OS
    end
    subgraph Host["Mac (nativo, GPU Metal)"]
        OL["Ollama :11434<br/>nemotron-3-nano:4b<br/>qwen2.5vl:7b"]
        VL["vLLM + vllm-metal :8001<br/>Qwen3-Embedding-0.6B"]
    end
    API -->|host.docker.internal| OL
    API -->|host.docker.internal| VL
    IN -->|host.docker.internal| OL
    IN -->|host.docker.internal| VL
```

**Por qué dos mundos:** Docker en macOS corre una VM Linux **sin acceso a la GPU Metal**. Dentro de un contenedor,
los modelos irían por CPU. Por eso Ollama y vLLM corren nativos en la Mac y los contenedores los llaman por
`host.docker.internal`; es la única excepción a "todo en Docker". El resto (bases de datos, API, ingesta,
frontend, ngrok) se levanta con un solo `docker compose up`.

**Flujo de una pregunta:**

```mermaid
sequenceDiagram
    participant F as Frontend
    participant A as API (/ask)
    participant R as Redis
    participant G as Agente (nemotron, Ollama)
    participant S as OpenSearch + vLLM
    participant P as PostgreSQL
    F->>A: POST /api/ask {question, session_id}
    A->>R: rate limit por IP · historial de la sesión
    alt primer turno y respuesta en caché
        R-->>A: Answer (cache_hit = true)
    else
        A->>G: pregunta + historial
        G->>S: search_paper(question, query_en) → hybrid_mixed
        S-->>G: 5 chunks (ids cortos C1…C5)
        G-->>A: {answer, citations, found_in_paper} → Answer con citas reales
        A->>R: guarda en caché (solo primer turno)
    end
    A->>P: messages + fila en runs (tokens, latencias, error)
    A-->>F: {answer, session_id, latency_ms, cache_hit, run_id}
```

**Flujo de la ingesta** (servicio `ingest`; corre una vez y termina, y se salta si el índice ya existe):

```mermaid
flowchart LR
    PDF[data/paper.pdf] --> P["1. parse<br/>Docling + HybridChunker<br/>secciones por numeración"]
    P --> T["tablas → markdown<br/>(pies recuperados del PDF)"]
    P --> FG["2. figures<br/>qwen2.5vl:7b describe<br/>cada figura con pie"]
    P --> TX[texto]
    T & FG & TX --> J[data/chunks.jsonl]
    J --> E["3. embed<br/>vLLM /v1/embeddings"]
    E --> I["4. index<br/>OpenSearch bulk"]
```

## 4. Hardware y modelos

**Equipo:** MacBook Pro con Apple M4 Pro (10 núcleos de rendimiento + 4 de eficiencia), **24 GB** de memoria
unificada y sin GPU NVIDIA. Software: macOS 26.6.2, Docker 28.1.1, Ollama 0.33.3, vLLM 0.34.0 + vllm-metal
0.34.0.dev20261127213144 (Python 3.12).

| Modelo (Hugging Face / Ollama)                                      | Rol                                                       | Servidor                   | Cuándo está cargado          |
| ------------------------------------------------------------------- | --------------------------------------------------------- | -------------------------- | ---------------------------- |
| `nemotron-3-nano:4b`                                                | LLM generador del agente                                  | Ollama (nativo)            | Siempre (demo)               |
| `qwen2.5vl:7b`                                                      | Describe las figuras en la ingesta; juez en la evaluación | Ollama (nativo)            | Solo en ingesta y evaluación |
| `Qwen/Qwen3-Embedding-0.6B`                                         | Embeddings (dim. 1024) de chunks y consultas              | vLLM + vllm-metal (nativo) | Siempre                      |
| Modelos de layout y TableFormer de Docling (`layout_heron_default`) | Análisis del PDF                                          | Contenedor `ingest` (CPU)  | Solo en ingesta              |

**Justificaciones:**

- **nemotron 4B y no 30B.** `nemotron-3-nano` sin tag (`latest`) es el de 30B, que necesita 18–24 GB y no cabe
  junto con Docker y los embeddings en 24 GB. El de 4B se carga con contexto de 8192 tokens, donde caben las
  instrucciones, 5 chunks (≤ 2.1k tokens) y el historial.
- **Qwen3-Embedding en lugar de Nemotron-Embed.** Probamos primero `nvidia/Nemotron-3-Embed-1B-BF16`. vllm-metal
  lo carga como modelo de generación (es un decoder bidireccional con pooling MEAN, y vllm-metal solo soporta
  pooling LAST en decoders) y falla con `ValueError: Received 146 parameters not in model`. El log completo está en
  [docs/evidencia/bloque1_vllm_nemotron_embed_fallo.log](docs/evidencia/bloque1_vllm_nemotron_embed_fallo.log).
  `Qwen/Qwen3-Embedding-0.6B` es el ejemplo oficial del plugin y funciona
  ([docs/evidencia/bloque1_vllm_qwen3_embed_ok.log](docs/evidencia/bloque1_vllm_qwen3_embed_ok.log)): dimensión
  1024, vectores ya normalizados y multilingüe (importa porque las preguntas vienen en español y el paper está en inglés).
- **vLLM (con vllm-metal) y Ollama nativos.** Docker en macOS no expone Metal; nativos usan la GPU de la M4 Pro.
  vLLM sirve los embeddings por `/v1/embeddings` y Ollama el LLM y el VLM, cada uno con un rol distinto.
- **"Thinking" de nemotron encendido.** Lo probamos con 5 preguntas: sin thinking el modelo **nunca llamó a
  `search_paper`** (0/5) y respondía de memoria; con thinking llama a la tool siempre, cita y rechaza bien, en
  10–18 s por respuesta. Un tope de `max_tokens=3072` por llamada evita razonamientos desbocados.

**RAM medida en la demo:**

| Componente                                                     | RAM                          |
| -------------------------------------------------------------- | ---------------------------- |
| Contenedores de Docker (suma de `docker stats`)                | 1.60 GB (OpenSearch 1.39 GB) |
| Ollama con `nemotron-3-nano:4b` cargado (contexto de 8192)     | 2.9 GB                       |
| vLLM con `Qwen3-Embedding-0.6B` (3 procesos, medido con `top`) | 3.3 GB                       |
| Ollama con `qwen2.5vl:7b` (solo en ingesta y evaluación)       | 6.0 GB                       |
| **Total en la demo** (sin `qwen2.5vl`)                         | **~7.8 GB de 24 GB**         |

vLLM se midió con `top` (columna MEM), porque en macOS la memoria que usa Metal/MLX no aparece en el RSS de `ps`. Durante la ingesta y la evaluación se suma `qwen2.5vl:7b` (~6 GB), para un pico de ~14 GB, dentro de los 24 GB.

## 5. Ingesta con Docling

Código: [ingest/ingest.py](ingest/ingest.py). Imagen con torch para CPU (la de PyPI para arm64 traía 3 GB de CUDA):
de 10.4 GB a 2.4 GB. Resultado: **109 chunks** (91 de texto, 11 de tablas, 7 de figuras), 0 sin sección o página,
máximo 441 tokens; 42 de referencias y 4 de portada (marcados para filtrarlos). La ingesta completa tarda
entre 92 y 109 s en nuestras corridas. Inspección: `python3 scripts/inspect_chunks.py`.

**Etapas:**

1. **parse:**
   - Docling 2.154 (`DocumentConverter`, sin OCR porque el PDF es nativo) y **`HybridChunker`** con el
     tokenizer de Qwen3-Embedding: tope de 448 tokens más la ruta de sección, con un límite duro de 512.
   - **Sección por numeración.** Docling entrega todos los encabezados al mismo nivel y el orden de lectura falla en
     dos columnas. Por eso la ruta se reconstruye con la numeración ("3.2.1" → `3. … / 3.2. … / 3.2.1. MQTT`).
     Los encabezados sin número se usan tal cual. El árbol resultante coincide con el del PDF (1–9, 3.2.1–3.2.15,
     3.3.1–3.3.8, 8.1.1–8.2).
   - **Tablas.** Cada tabla es su propio chunk: pie + markdown compacto, y si no cabe se parte por filas repitiendo
     el encabezado. En 4 de las 10 tablas Docling no vinculó el pie; se recupera leyendo con pypdfium2 la franja
     encima de la tabla. Las 10 tablas tienen pie.
   - **Referencias y portada.** Las referencias quedan con `section="References"` e `is_reference=true`; la portada
     (revista, autores, afiliaciones, "Article info") con `is_front_matter=true`. La búsqueda excluye ambas.
2. **figures:** solo figuras con pie y tamaño razonable (se descartan logos y el ORCID). **Qwen2.5-VL 7B**
   describe cada una con un prompt que pide todas las etiquetas visibles y la disposición de los elementos.
   El texto del chunk es el pie + la descripción.
3. **embed:** vLLM `/v1/embeddings` en lotes de 16; el pasaje se embebe como `"{sección}\n{texto}"` sin prefijo.
4. **index:** índice `paper_chunks` en OpenSearch con carga masiva (bulk); se verifica que el conteo coincida.

**Ejemplos reales** de `data/chunks.jsonl`, que genera la ingesta y no se versiona (texto recortado):

```json
{
  "id": "c-7a28947d9171",
  "kind": "text",
  "section": "3. Internet of things (IoT) infrastructure,protocol, application / 3.2. Standard protocol / 3.2.1. MQTT",
  "page": 3,
  "caption": null,
  "tokens": 131,
  "text": "MQTT stands for transportation of MQ Telemetry. It is a straightforward and lightweight messaging protocol for publishing / subscribe, designed for restricted devices and low bandwidth, high latency, or unreliable networks. The design principles are to minimize the requirements for network bandwidth…"
}
```

```json
{
  "id": "c-dc6035b09508",
  "kind": "table",
  "section": "3. Internet of things (IoT) infrastructure,protocol, application / 3.2. Standard protocol / 3.2.1. MQTT",
  "page": 4,
  "caption": "Table 2 Protocols & attacks on IoT layers.",
  "tokens": 266,
  "text": "Table 2 Protocols & attacks on IoT layers.\n\n| Protocols & possible attacks in IoT layers - Layer | … - Protocol name | … - Possible security attack |\n|---|---|---|\n| Application | MQTT, CoAP, REST, AMQP | Repudiation Attack, DDoS Attack, HTTP Flood Attack, SQL Injection Attack, Cross-Site Scripting, Parameter Tampering, Slowloris Attack |\n| Transport Network | TCP, UDP, DCCP, SCTP, …"
}
```

```json
{
  "id": "c-5e88933dfbbf",
  "kind": "figure",
  "section": "7. Security issue address using blockchain technology",
  "page": 11,
  "caption": "Fig. 7. Blockchain based different IoT applications.",
  "tokens": 213,
  "text": "Fig. 7. Blockchain based different IoT applications.\n\nLabels: Smart Home, Smart Healthcare, Wearable Technology, Smart Agriculture, Smart Contract, Blockchain Network, End User, Query Information, Return Query Results, Run Smart Contract, Get Notification Layout: The figure is divided into two main sections. On the left, there are four icons…"
}
```

## 6. Recuperación

Código: [backend/app/retrieval.py](backend/app/retrieval.py). Detalle del índice: [docs/indice_opensearch.md](docs/indice_opensearch.md).

**Índice `paper_chunks`** (un documento por chunk):

| Campo                             | Tipo                                                                                                                 |
| --------------------------------- | -------------------------------------------------------------------------------------------------------------------- |
| `embedding`                       | `knn_vector`, **dimensión 1024**, método **HNSW** (motor lucene, m=16, ef_construction=100), espacio **cosinesimil** |
| `text`, `caption`                 | `text` con analizador **`english`** (BM25 con stemming)                                                              |
| `section`                         | `text` (`english`) + subcampo `section.raw` (`keyword`)                                                              |
| `page`, `tokens`                  | `integer`                                                                                                            |
| `kind`, `id`                      | `keyword`                                                                                                            |
| `is_reference`, `is_front_matter` | `boolean` (filtros)                                                                                                  |

**Búsqueda `hybrid_mixed`** (la que usa el agente):

- **BM25** recibe palabras clave **en inglés**, porque el índice usa el analizador `english`; las escribe el LLM.
- **k-NN** recibe la pregunta **en el idioma del usuario**: el embedding es multilingüe y traducir le quita precisión.
  La consulta lleva la instrucción de Qwen3: `Instruct: Given a question, retrieve passages from a scientific survey that answer the question\nQuery:{pregunta}`.
- Se fusionan con **RRF (k=60)** sobre el top-20 de cada método → **top-5**, excluyendo referencias y portada.
- Los embeddings de las consultas se guardan en Redis.

**Evaluación** (16 preguntas con respuesta de `data/eval_questions.jsonl`: 10 de texto, 3 de tablas, 3 de figuras;
script [scripts/eval_retrieval.py](scripts/eval_retrieval.py), resultados completos en
[data/eval_retrieval.md](data/eval_retrieval.md)). Un acierto es un chunk del top-k de la sección, tabla o
figura esperada. Las consultas en inglés las generó el LLM y quedaron guardadas en `data/eval_queries_en.jsonl`
para que la evaluación sea reproducible.

| Método                    | Consulta                                  | Hit@1    | Hit@3    | Hit@5    | MRR@5    |
| ------------------------- | ----------------------------------------- | -------- | -------- | -------- | -------- |
| bm25                      | pregunta original (es)                    | 0.19     | 0.38     | 0.50     | 0.31     |
| knn                       | pregunta original (es)                    | 0.94     | 1.00     | 1.00     | 0.97     |
| hybrid                    | pregunta original (es)                    | 0.38     | 0.69     | 0.81     | 0.55     |
| bm25                      | consulta traducida (en)                   | 0.81     | 1.00     | 1.00     | 0.89     |
| knn                       | consulta traducida (en)                   | 0.81     | 1.00     | 1.00     | 0.90     |
| hybrid                    | consulta traducida (en)                   | 0.94     | 1.00     | 1.00     | 0.96     |
| **hybrid_mixed** (agente) | BM25: traducida (en) + kNN: original (es) | **1.00** | **1.00** | **1.00** | **1.00** |

**La búsqueda híbrida mejora la recuperación:**

- Con la consulta en inglés, la híbrida (0.94 en Hit@1) supera a BM25 y a k-NN por separado (0.81 cada uno).
- `hybrid_mixed` le da a cada método la consulta con la que mejor funciona y es la única configuración que pone el
  chunk correcto en primer lugar en las 16 preguntas.
- Con la misma consulta en español la híbrida empeora (0.38), porque BM25 con el analizador `english` no entiende
  español y mete ruido.
- Las 4 preguntas sin respuesta no se distinguen por puntaje: el coseno del top-1 es 0.735–0.782, contra
  0.758–0.889 en las que sí tienen respuesta. Por eso el rechazo lo decide el agente, no un umbral.
- **Cautela:** son 16 preguntas, así que cada una mueve 0.06.

**Parámetros:**

- **top-k = 5:** con la consulta en inglés, k-NN y la híbrida dejan el chunk correcto entre los lugares 1 y 3
  (Hit@3 = 1.00). 5 chunks son ≤ 2.1k tokens (media de 203 por chunk) y caben en el contexto de 8192 de nemotron
  junto con las instrucciones y el historial.
- **20 candidatos por método:** hay 63 chunks buscables (109 − 42 de referencias − 4 de portada); 20 es ~1/3 del
  índice. Con más, la fusión se acerca al índice completo y el ruido de un método diluye al otro.
- **RRF k = 60:** es el valor estándar (Cormack et al., 2009). RRF usa posiciones y no puntajes, así que no hay que
  normalizar BM25 (sin tope: 2.4–17.1 aquí) contra el coseno (comprimido en 0.74–0.89).
- **Chunks de ~448–512 tokens:** respetan los límites de sección, de modo que cada subsección corta es un solo chunk
  y su sección sirve de cita exacta. 9 de 10 tablas caben enteras. Con chunks más chicos se partirían tablas y
  párrafos; con más grandes se mezclarían secciones y el embedding perdería foco.

## 7. Agente

Código: [backend/app/agent.py](backend/app/agent.py). **Pydantic AI 2.77** con `OllamaModel` (API compatible con OpenAI de Ollama),
`temperature=0`.

- **Tool `search_paper(question, query_en)`:**
  - `query_en` son las palabras clave en inglés que escribe el LLM y van a BM25.
  - k-NN usa la pregunta **original** del request en el primer turno (lo mismo que se midió en la evaluación) y la
    `question` autocontenida que escribe el LLM cuando hay historial ("¿y para qué tipo de dispositivos es adecuado?"
    → "¿Para qué tipo de dispositivos es adecuado MQTT?").
  - Devuelve, por chunk: id, section, page, kind, caption y text.
- **Salida tipada:** `output_type=NativeOutput(final_answer)` y el agente devuelve el modelo `Answer` del contrato
  ([backend/app/schemas.py](backend/app/schemas.py)).
  - Ollama fuerza el JSON del esquema con gramática, así que nunca llega JSON inválido.
  - Con el modo por defecto (una tool de salida), el modelo de 4B respondía con texto libre o inventaba campos.
- **Las citas no se le confían al LLM.** El modelo solo devuelve los ids de los chunks que usó. `final_answer` llena
  `section`, `page` y `kind` desde los chunks que `search_paper` devolvió de verdad y descarta los ids inventados.
- **Ids cortos `C1`…`C5`:**
  - El LLM ve esos ids, no los `chunk_id` reales.
  - Con los hashes (`c-1fae5c881f4c`), el modelo copiaba mal y mezclaba dos ids.
  - Con números simples, los confundía con las referencias bibliográficas de las tablas (`[80]`).
- **Validaciones en código:**

| Situación                                     | Qué pasa                                                                  |
| --------------------------------------------- | ------------------------------------------------------------------------- |
| El LLM responde sin llamar a `search_paper`   | `ModelRetry`: se le pide buscar primero                                   |
| `found_in_paper=true` sin ninguna cita válida | Un `ModelRetry` con la lista de ids válidos; si vuelve a fallar → rechazo |
| `found_in_paper=false`                        | La respuesta se fuerza a "No está en el artículo." sin citas              |
| Marcas `[C1]` dentro del texto                | Se quitan antes de responder y de guardar el historial                    |

- **Manejo de errores:** toda falla responde `500 {"detail": "..."}` y queda registrada en `runs` con su `error`
  y las métricas parciales (ver [docs/evidencia/bloque5_admin.txt](docs/evidencia/bloque5_admin.txt)).

| Error                                                      | Mensaje registrado                                          |
| ---------------------------------------------------------- | ----------------------------------------------------------- |
| El LLM no responde en `LLM_TIMEOUT_SECONDS` (120 s)        | "Tiempo agotado: el LLM no respondió en 120 s"              |
| Ollama caído o error HTTP                                  | "El LLM (Ollama) no está disponible: …"                     |
| Salida inválida tras los reintentos de Pydantic AI         | "Salida inválida del LLM tras los reintentos: …"            |
| Se excede `UsageLimits` (6 requests, 3 llamadas a la tool) | "Límite de uso del agente excedido: …"                      |
| Recuperación vacía                                         | Sin chunks no hay citas válidas → "No está en el artículo." |

- **System prompt** (instrucciones del agente, en inglés porque el modelo las sigue mejor así):

```text
You answer questions about ONE scientific article, using only the passages returned by the search_paper tool.

Rules:
1. ALWAYS call search_paper before answering, even if you think you know the answer.
   - question: the user's question rewritten to be self-contained, in the user's language. If it refers to earlier turns,
     resolve the reference (e.g. "and its disadvantage?" -> "What is the disadvantage of MQTT?").
   - query_en: English search keywords for the question (technical terms, acronyms, "Table N" or "Fig. N" if mentioned).
2. Answer ONLY with information that appears in the returned chunks. Do not use outside knowledge.
   Never invent numbers, percentages, authors, dates or references.
3. Answer in the same language as the user's question. Be concise: 1-4 sentences or a short list.
4. In citations, list the ids of the chunks that support the answer, exactly as returned by search_paper (e.g. ["C1", "C3"]).
   Numbers in brackets inside the text, such as [80], are the article's bibliography references, NOT chunk ids.
5. If the chunks do not answer the question, the answer must be exactly "No está en el artículo.", with found_in_paper=false
   and citations=[]. Be strict with questions that are close to the topic but not covered: for example, if the
   question asks for a percentage, a number or a fact that does not appear in the chunks, reject it; do not guess.
```

Ejemplos de `POST /ask` con curl (texto, tabla, figura, dos rechazos y un acierto de caché):
[docs/evidencia/bloque5_ask.txt](docs/evidencia/bloque5_ask.txt). Conversación de dos turnos:
[docs/evidencia/bloque5_sesion.txt](docs/evidencia/bloque5_sesion.txt).

## 8. Evaluación de respuestas

Script: [scripts/eval_answers.py](scripts/eval_answers.py). Preguntas:
[data/eval_questions.jsonl](data/eval_questions.jsonl) (20: 10 de texto en secciones distintas, 3 de tablas,
3 de figuras y 4 sin respuesta en el paper). Resultados: [data/eval_answers.md](data/eval_answers.md) y
[data/eval_results.csv](data/eval_results.csv).

**Procedimiento:**

- Las 20 preguntas pasan por `POST /ask` en orden, una a la vez y sin sesión.
- Antes de cada una se borra su entrada de la caché, así que todas corren el agente (`cache_hit=false`).
- Después se descarga nemotron y se carga el juez.

**Criterio:**

- **Rechazo correcto** (4 sin respuesta): `found_in_paper=false` y respuesta exactamente "No está en el artículo.".
- **Cita correcta** (16): alguna cita coincide con lo esperado. En texto, la sección contiene la esperada
  (p. ej. "3.2.1. MQTT"). En tablas y figuras, el pie del chunk citado empieza con "Table N"/"Fig. N" o el chunk
  es de ese tipo y está en la página esperada.
- **Respuesta correcta** (juez): el juez parte la respuesta esperada en hechos clave y marca cuáles dice el agente.
  El código decide: todos y sin contradicción → correcta; algunos → parcial; ninguno → incorrecta.
- **Faithfulness** (juez): el juez parte la respuesta en afirmaciones y marca cuáles están en el **texto** de los
  chunks citados. El código decide: todas → sí; algunas → parcial; ninguna → no.

| Métrica                                                  | Resultado       |
| -------------------------------------------------------- | --------------- |
| Respuestas correctas (juez)                              | **14 / 16**     |
| Respuestas parciales (juez)                              | 1 / 16 (q11)    |
| Respuestas incorrectas (juez)                            | 1 / 16 (q15)    |
| Citas correctas                                          | **16 / 16**     |
| Rechazos correctos ("No está en el artículo.")           | **4 / 4**       |
| Faithfulness sí / parcial / no (16 respuestas con citas) | 14 / 2 / 0      |
| Latencia promedio / p95 (sin caché)                      | 12.8 s / 15.9 s |
| Errores                                                  | 0               |

| id  | Tipo   | Pregunta                                                               | Respuesta                                                                                  | Cita correcta | Juez             | Faithfulness | Latencia |
| --- | ------ | ---------------------------------------------------------------------- | ------------------------------------------------------------------------------------------ | ------------- | ---------------- | ------------ | -------- |
| q01 | text   | ¿Qué ventaja ofrece, frente a TCP y UDP, el protocolo de transporte o… | Ofrece la capacidad de multi‑homing y rutas redundantes, lo que aumenta la resiliencia y … | sí            | correcta         | si           | 12.9 s   |
| q02 | text   | En el ámbito agrícola con IoT, ¿qué problemas de seguridad siguen sin… | Según los autores, aún persisten problemas de seguridad en la agricultura con IoT, como l… | sí            | correcta         | si           | 10.1 s   |
| q03 | text   | ¿Cómo opera el ataque en el que un intruso establece un túnel entre d… | El ataque de túnel, llamado ataque de wormhole, funciona creando un túnel entre dos nodos… | sí            | correcta         | parcial      | 13.4 s   |
| q04 | text   | ¿Qué ejemplo dan los autores de una decisión que debe tomarse antes d… | Los autores dan como ejemplo predecir un incendio en una cocina o en un área industrial y… | sí            | correcta         | si           | 11.6 s   |
| q05 | text   | ¿Qué técnica se propone para detectar adversarios en entornos IoT den… | Se propone la técnica de estimación de gran margen coseno (LMCE) para detectar adversario… | sí            | correcta         | si           | 10.5 s   |
| q06 | text   | ¿Qué son los contratos inteligentes en una red blockchain y para qué … | Los contratos inteligentes son programas autónomos que implementan la lógica de negocio e… | sí            | correcta         | parcial      | 12.3 s   |
| q07 | text   | ¿Cuántos trabajos sobre inteligencia artificial encontraron los autor… | Los autores encontraron 6 trabajos sobre inteligencia artificial que abordan problemas de… | sí            | correcta         | si           | 17.5 s   |
| q08 | text   | ¿Qué característica deben tener los protocolos de seguridad diseñados… | Los protocolos de seguridad deben ser ligeros para cumplir con las restricciones de recur… | sí            | correcta         | si           | 12.9 s   |
| q09 | text   | ¿Cuáles son las tres tecnologías emergentes que los autores concluyen… | Los autores concluyen que las tres tecnologías emergentes que pueden hacer más seguros lo… | sí            | correcta         | si           | 12.5 s   |
| q10 | text   | ¿Por qué el procesamiento en el borde de la red con dispositivos fog … | El procesamiento en el borde con dispositivos fog hace al sistema más vulnerable porque e… | sí            | correcta         | si           | 13.9 s   |
| q11 | table  | Según la tabla de protocolos y ataques por capa, ¿qué ataques se asoc… | Los ataques asociados a la capa física son el daño físico y la destrucción de componentes… | sí            | parcial          | si           | 14.1 s   |
| q12 | table  | ¿Qué modelos de aprendizaje automático se compararon para predecir at… | Los modelos de aprendizaje automático comparados fueron Logistic Regression, Support Vect… | sí            | correcta         | si           | 13.2 s   |
| q13 | table  | ¿Qué marco basado en blockchain de consorcio rastrea las interaccione… | El marco es TrustChain, un consorcio basado en blockchain que rastrea las interacciones e… | sí            | correcta         | si           | 12.8 s   |
| q14 | figure | Además de los nodos sensores, ¿qué componentes aparecen en el diagram… | Además de los nodos sensores, el diagrama Fig. 1 incluye otros nodos, un gateway de nube,… | sí            | correcta         | si           | 14.6 s   |
| q15 | figure | En el modelo detallado de ML en una aplicación IoT, ¿qué tres element… | Los tres elementos que salen hacia abajo desde el centro de integración IoT son Device Co… | sí            | incorrecta       | si           | 15.9 s   |
| q16 | figure | ¿Qué cuatro áreas de aplicación IoT se conectan a la red blockchain e… | Las cuatro áreas de aplicación IoT que se conectan a la red blockchain en la figura son S… | sí            | correcta         | si           | 11.0 s   |
| q17 | none   | ¿Qué porcentaje de dispositivos IoT domésticos sufrió ataques de rans… | No está en el artículo.                                                                    | —             | rechazo correcto | —            | 12.3 s   |
| q18 | none   | ¿Cómo se aplica el aprendizaje federado para proteger la privacidad d… | No está en el artículo.                                                                    | —             | rechazo correcto | —            | 9.9 s    |
| q19 | none   | ¿Qué leyes de protección de datos, como el GDPR europeo, deben cumpli… | No está en el artículo.                                                                    | —             | rechazo correcto | —            | 10.6 s   |
| q20 | none   | ¿Qué porcentaje de exactitud alcanza el mejor modelo de ML para detec… | No está en el artículo.                                                                    | —             | rechazo correcto | —            | 14.7 s   |

q20 es una trampa: el paper compara modelos de ML para detectar DoS, pero no da porcentajes de exactitud, y el
agente la rechaza en vez de inventar un número.

**El juez:**

- **Modelo:** `qwen2.5vl:7b` en modo solo texto, **distinto del generador** para que el modelo no se califique a sí
  mismo, con `temperature=0` y salida con esquema JSON.
- **Qué ve:** la pregunta, la respuesta esperada, la del agente y el texto de los chunks citados. Nunca ve la
  sección ni la página esperadas.
- **Auditoría:** en el CSV queda la lista ✓/✗ de cada veredicto.
- **Primer intento descartado:** al pedirle el veredicto directo, calificó q11 como "correcta" aunque falta un
  ataque, y su faithfulness era inconsistente. Con las listas de hechos y afirmaciones, q11 → parcial y q15 →
  incorrecta, que coincide con la revisión manual.

**Limitaciones del juez:**

- **Es indulgente en faithfulness:** en q11 y q15 dio "sí" con argumentos que no están literalmente en el chunk.
- **Faithfulness mide fidelidad a los chunks citados, no verdad:** la respuesta de q15 es fiel a la descripción
  (equivocada) de la Fig. 4.
- **Tiene ruido:** entre dos versiones del prompt cambiaron 13 de 16 calificaciones de faithfulness.

**Revisión humana:** comparación de los veredictos del juez con lo leido directamente del paper, el equipo tiene el paper con las respuestas marcadas y con eso compararon.

## 9. Persistencia y caché

**PostgreSQL** ([infra/init.sql](infra/init.sql), con `COMMENT ON` en cada tabla y en las columnas de métricas):

- **Esquema:** normalizado. Una conversación tiene muchos mensajes y muchas corridas; `runs.conversation_id` queda
  `NULL` si se borra la conversación.
- **Índices:** `runs(created_at)` para los filtros por fecha de `/admin` y `messages(conversation_id, created_at)`
  para leer una conversación en orden.

```mermaid
erDiagram
    conversations ||--o{ messages : tiene
    conversations |o--o{ runs : registra
    conversations {
        uuid id PK "es el session_id del frontend"
        timestamptz created_at
        timestamptz last_seen
    }
    messages {
        uuid id PK
        uuid conversation_id FK
        text role "user | assistant"
        text content
        timestamptz created_at
    }
    runs {
        uuid id PK
        uuid conversation_id FK "NULL si se borra la conversación"
        text question
        text answer
        boolean found_in_paper
        int input_tokens
        int output_tokens
        int latency_ms "total de /ask"
        int retrieval_ms "búsqueda híbrida"
        int llm_ms "agente / LLM"
        boolean cache_hit
        text model
        text embed_model
        text_array retrieved_chunk_ids
        text error "NULL si terminó bien"
        timestamptz created_at
    }
```

**Redis** (justificación: datos efímeros y de acceso en milisegundos que no deben ir a PostgreSQL):

| Clave                                 | Contenido                                                                                           | TTL                                 |
| ------------------------------------- | --------------------------------------------------------------------------------------------------- | ----------------------------------- |
| `answer:<sha1(pregunta normalizada)>` | `Answer` en JSON; solo preguntas de primer turno (con historial, la respuesta depende del contexto) | 10 min (`ANSWER_CACHE_TTL_SECONDS`) |
| `session:<uuid>`                      | Últimos 6 mensajes de la conversación (se pasan al agente como historial)                           | 24 h (`SESSION_TTL_SECONDS`)        |
| `emb:<sha1(modelo + consulta)>`       | Embedding de la consulta (evita llamar a vLLM con la misma consulta)                                | 24 h (`CACHE_TTL_SECONDS`)          |
| `rl:<ip>:<minuto>`                    | Contador del rate limit (30 por minuto por IP → 429)                                                | 60 s                                |
| `stats:embed_cache`                   | Aciertos y fallos de la caché de embeddings                                                         | Sin TTL                             |

Redis tiene un tope de 256 MB con expulsión LRU. La evidencia del rate limit está en
[docs/evidencia/bloque5_rate_limit.txt](docs/evidencia/bloque5_rate_limit.txt): 30 requests con 200 y del 31 en
adelante, 429.

**Efecto medido de la caché de respuestas** ([scripts/bench_cache.py](scripts/bench_cache.py),
[data/bench_cache.md](data/bench_cache.md)): 5 preguntas de primer turno, 1 vez sin caché y 3 con caché cada una.

| Caso                        | Requests | Promedio (ms) | p95 (ms) |
| --------------------------- | -------- | ------------- | -------- |
| Sin caché (corre el agente) | 5        | 11,980        | 13,064   |
| Con caché de Redis          | 15       | 6.3           | 15.0     |

Con caché la respuesta es ~1,892 veces más rápida.

| Pregunta     | Sin caché (ms) | Con caché, promedio (ms) |
| ------------ | -------------- | ------------------------ |
| q02 (text)   | 10,310         | 9.7                      |
| q06 (text)   | 13,064         | 6.3                      |
| q12 (table)  | 12,913         | 6.0                      |
| q16 (figure) | 11,630         | 4.7                      |
| q17 (none)   | 11,984         | 5.0                      |

## 10. Panel /admin

API: `GET /admin/stats` y `GET /admin/runs`, documentados en [docs/contrato_api.md](docs/contrato_api.md).
Todo se lee de **PostgreSQL** (tabla `runs`, más `conversations` para el conteo).

- **Protección:** header `X-Admin-Token` comparado en tiempo constante (`secrets.compare_digest`) con
  `ADMIN_TOKEN` del `.env`. Si falta o es incorrecto: `401 {"detail": "Token de administrador inválido o faltante."}`.
- **Métricas (`/admin/stats`):**
  - totales de corridas y conversaciones;
  - tokens de entrada y salida;
  - latencia promedio y p95 (`percentile_cont(0.95)`);
  - latencia por etapa (búsqueda y LLM);
  - tasa de aciertos de caché y número de errores;
  - uso por modelo;
  - actividad por hora (últimas 24 h, o el rango `from`/`to`).
- **Corridas (`/admin/runs`):** pregunta, respuesta, tokens, latencias, caché, modelo y error de cada corrida, con
  los filtros `limit`, `errors_only`, `model`, `from` y `to`.
- **Verificación** ([docs/evidencia/bloque5_admin.txt](docs/evidencia/bloque5_admin.txt)):
  - sin token y con token incorrecto → 401;
  - con token, los números coinciden con consultas SQL directas sobre `runs`;
  - `errors_only=true` devuelve solo las corridas con error.

<img src="docs/admin1.png" alt="admin_1" width="100%">
<img src="docs/admin2.png" alt="admin_1" width="100%">

## 11. Interfaz React

Código: [frontend/](frontend/). React 19 + React Router 7 + Recharts 3, con Vite 8 y TypeScript. Contrato con el
backend: [docs/contrato_api.md](docs/contrato_api.md); los tipos están en [frontend/src/types.ts](frontend/src/types.ts).

- **Build y servicio:** [frontend/Dockerfile](frontend/Dockerfile) es multi-stage.
  - `node:22-alpine` corre `npm ci` y `npm run build` (`tsc -b && vite build`).
  - nginx sirve `dist/` con [infra/nginx.conf](infra/nginx.conf): fallback de la SPA (recargar `/admin` no da 404)
    y proxy de `/api/*` → `api:8000`.
  - Todo queda en un solo origen (`localhost:8080` o la URL de ngrok).
- **Llamadas a la API** ([frontend/src/api.ts](frontend/src/api.ts)):
  - Todas van a `/api/...`.
  - Un error HTTP se convierte en `ApiError(status, detail)` con el `detail` del backend; status 0 significa que no
    hubo conexión.
  - Con `VITE_USE_MOCK=true` usa datos simulados (`src/mocks.ts`) para desarrollar sin backend; en la imagen está en
    `false`.
  - En desarrollo, `npm run dev` hace de proxy de `/api` → `localhost:8000` (`vite.config.ts`).

**`/` — Chat** ([frontend/src/pages/Chat.tsx](frontend/src/pages/Chat.tsx)):

- **Historial entre turnos:** manda `POST /api/ask` con `{question, session_id}`. Guarda el `session_id` que devuelve
  la API y los mensajes en `sessionStorage`, así la conversación sigue al recargar la pestaña. "Nueva conversación"
  la reinicia.
- **Carga:** mientras responde el agente aparece "Buscando en el artículo y redactando la respuesta… N s", con un
  contador de segundos, y el cuadro de texto se desactiva.
- **Errores:** banner con mensaje propio para `429` ("Demasiadas preguntas seguidas…") y para la falta de
  conexión; para lo demás muestra el `detail` del servidor. La pregunta que falló regresa al cuadro de texto.
- **Citas:** bajo cada respuesta aparecen el tipo (Texto / Tabla / Figura), "§ sección · p. página", la latencia y
  "desde caché" cuando aplica.
- **Rechazos:** "No está en el artículo." se muestra con estilo distinto, sin citas y con la nota "Sin evidencia
  en el artículo.".

**`/admin` — Panel** ([frontend/src/pages/Admin.tsx](frontend/src/pages/Admin.tsx)):

- **Acceso:** pide el token, lo guarda en `sessionStorage` y lo manda en `X-Admin-Token`. Un `401` cierra la sesión
  con "Token incorrecto.".
- **Filtros:** desde / hasta (fecha y hora, enviadas en ISO), solo errores, modelo (lista tomada de `by_model`) y
  límite (1–500).
- **KPIs:** corridas, conversaciones, tokens de entrada y de salida, latencia promedio y p95, tasa de cache hit y
  errores.
- **Gráficas:** actividad por hora y latencia promedio por etapa (recuperación contra LLM).
- **Tablas:** uso por modelo y corridas recientes (hora, pregunta, respuesta desplegable, tokens in/out, latencia,
  caché y modelo). Las corridas con error se resaltan y muestran el mensaje de error.

**Verificado contra la API real** (por nginx en `localhost:8080`):

- `/` y `/admin` cargan, también al recargar.
- `/api/ask` y `/api/admin/*` responden a través del proxy.
- Las respuestas reales de `/api/ask`, `/api/admin/stats` y `/api/admin/runs` coinciden campo por campo y en tipos
  con las interfaces de `types.ts`.
- Los filtros con el formato que manda el panel (fechas ISO, `model`, `errors_only`) funcionan.

<img src="docs/chat1.png" alt="chat_1" width="100%">
<img src="docs/chat2.png" alt="chat2" width="100%">

## 12. Instalación reproducible

**Requisitos:**

- Mac con Apple Silicon (probado en M4 Pro, 24 GB).
- [Docker Desktop](https://www.docker.com/products/docker-desktop/) con al menos 8 GB de memoria asignada.
- [Ollama](https://ollama.com/) 0.33 o más reciente.
- vLLM con el plugin [vllm-metal](https://github.com/vllm-project/vllm-metal), instalado siguiendo la guía de su
  repositorio en un entorno de Python 3.12. Nosotros lo dejamos en `~/.venv-vllm-metal` (vLLM 0.34.0 + vllm-metal
  0.34.0.dev20261127213144); si está en otra ruta, se indica con `VLLM_METAL_VENV`.
- Una cuenta gratuita de [ngrok](https://ngrok.com/) para el túnel público (opcional en local).

**Pasos:**

```bash
git clone <url-del-repo> && cd agente_academico

# 1. Variables de entorno: copiar y reemplazar los valores <...> (contraseña, ADMIN_TOKEN, tokens de ngrok y HF)
cp .env.example .env
openssl rand -hex 32          # úsalo como ADMIN_TOKEN

# 2. El paper (no se versiona, ver sección 2)
cp ~/Downloads/<archivo-del-articulo>.pdf data/paper.pdf

# 3. Ollama: contexto de 8192 tokens. Si usas la app de Ollama: Settings > Context length = 8192
#    (si no, start_models.sh arranca `ollama serve` con OLLAMA_CONTEXT_LENGTH=8192)

# 4. Todo con un solo comando: modelos nativos + docker compose up
./scripts/start_all.sh
```

`start_all.sh` hace lo siguiente:

1. Revisa que existan `.env` y `data/paper.pdf` y que Docker esté corriendo.
2. Corre [scripts/start_models.sh](scripts/start_models.sh): arranca Ollama, descarga `nemotron-3-nano:4b` y
   `qwen2.5vl:7b` si faltan, y levanta vLLM con `Qwen/Qwen3-Embedding-0.6B` en `:8001`.
3. Corre `docker compose up -d --build` desde `infra/`. La primera vez construye las imágenes y corre la ingesta,
   que tarda unos 2 min y descarga los modelos de Docling y el tokenizer.
4. Espera a que `/healthz` responda.

Equivalente manual: `./scripts/start_models.sh` y luego `cd infra && docker compose up -d --build`.

**Verificación:**

```bash
cd infra && docker compose ps                  # todos "healthy"; ingest "Exited (0)"
curl -s localhost:8000/healthz                 # {"status":"ok","checks":{"postgres":"ok","redis":"ok","opensearch":"ok"}}
curl -s localhost:8000/ask -H 'Content-Type: application/json' \
     -d '{"question":"¿Qué es MQTT?","session_id":null}'
# Chat: http://localhost:8080/   ·   Admin: http://localhost:8080/admin
```

**Re-ingerir** (si cambia el PDF): `cd infra && docker compose run --rm -e FORCE_REINGEST=true ingest`.

**Reproducir las evaluaciones** (corren dentro de la imagen de la API):

```bash
cd infra
docker compose run --rm --no-deps -v ../scripts:/app/scripts:ro -v ../data:/app/data api python scripts/eval_retrieval.py
docker compose run --rm --no-deps -v ../scripts:/app/scripts:ro -v ../data:/app/data api python scripts/eval_answers.py
docker compose run --rm --no-deps -v ../scripts:/app/scripts:ro -v ../data:/app/data api python scripts/bench_cache.py
```

**Detener:** `cd infra && docker compose down` y `./scripts/start_models.sh stop` (detiene vLLM).

## 13. Docker y ngrok

Archivo: [infra/docker-compose.yml](infra/docker-compose.yml). Un solo `docker compose up -d` (desde `infra/`)
levanta todo, en este orden de dependencias:

| Servicio     | Imagen                                                                | Healthcheck                                                                         | Volumen / puerto                                                                             |
| ------------ | --------------------------------------------------------------------- | ----------------------------------------------------------------------------------- | -------------------------------------------------------------------------------------------- |
| `postgres`   | `postgres:16-alpine`                                                  | `pg_isready`                                                                        | `pgdata`; `init.sql` crea el esquema; `127.0.0.1:5433`                                       |
| `redis`      | `redis:8.4-alpine` (256 MB, LRU)                                      | `redis-cli ping`                                                                    | `127.0.0.1:6379`                                                                             |
| `opensearch` | `opensearchproject/opensearch:3.10.1` (single-node, heap 512 MB–1 GB) | `_cluster/health` ≥ yellow                                                          | `osdata`; `127.0.0.1:9200`                                                                   |
| `ingest`     | build `ingest/Dockerfile`                                             | One-shot: termina con código 0 (la API espera con `service_completed_successfully`) | `../data` (entra el PDF, sale `chunks.jsonl`) y `datavol` (caché de modelos de Hugging Face) |
| `api`        | build `backend/`                                                      | `GET /healthz` (revisa Postgres, Redis y OpenSearch)                                | `127.0.0.1:8000`                                                                             |
| `frontend`   | build `frontend/` (nginx)                                             | `wget /`                                                                            | `8080`                                                                                       |
| `ngrok`      | `ngrok/ngrok:3.39.13-alpine`                                          | API local de ngrok con `public_url`                                                 | —                                                                                            |

- **Dependencias:** cada servicio espera a los anteriores con `depends_on: condition: service_healthy`.
  `api` e `ingest` llegan a los modelos del host por `extra_hosts: host.docker.internal:host-gateway`.
- **Perfiles:** no se usan, porque todo lo necesario para la demo levanta junto. La ingesta se salta sola si el
  índice ya existe (`FORCE_REINGEST=false`).
- **Seguridad:** OpenSearch corre sin su plugin de seguridad solo porque se publica únicamente en `127.0.0.1`.
  Las credenciales viven en `.env`, que está en `.gitignore`; solo se versiona `.env.example`, con placeholders.
- **Exponer la demo con ngrok:** el servicio `ngrok` abre un túnel HTTPS hacia `frontend:80` en el **dominio fijo
  gratuito** de ngrok (`NGROK_DOMAIN`), autenticado con `NGROK_AUTHTOKEN`; las dos variables vienen del `.env`.
  - **Una sola URL:** como nginx sirve la SPA y hace de proxy a la API, una sola URL pública da el chat, `/admin` y
    la API (`/api/...`).
  - **El dominio no está en ningún archivo versionado:** el servicio corre `ngrok http --url=$NGROK_DOMAIN
frontend:80` dentro de `sh -c`, para que la variable se lea del entorno del contenedor (el compose no interpola
    `../.env`). Si `NGROK_DOMAIN` está vacío, ngrok asigna una URL aleatoria.
  - **Verificado:** la URL pública usa el dominio de `NGROK_DOMAIN` y responde `/api/healthz` (200), `/` y `/admin`
    (la SPA) y `/api/admin/stats` sin token (401).
  - **Cómo probarla:** `curl -H 'ngrok-skip-browser-warning: 1' https://<NGROK_DOMAIN>/api/healthz`. El header
    evita la página de aviso que ngrok muestra en el plan gratuito.
  - **Inspector local** (dentro del contenedor): `cd infra && docker compose exec ngrok wget -qO- http://127.0.0.1:4040/api/tunnels`.

## 14. Extra

- **Qwen2.5-VL para figuras (implementado):** `qwen2.5vl:7b` describe las 7 figuras del paper en la ingesta.
  Transcribe sus etiquetas internas (por ejemplo, las cuatro áreas de la Fig. 7), que no existen en el texto del
  PDF. Con eso el agente responde q14 y q16.
- **LLM como juez (implementado):** `qwen2.5vl:7b` califica corrección y faithfulness de las 16 respuestas (sección 8).
- **Reranker:** no implementado.
- **Streaming de respuestas:** no implementado.

## 15. Limitaciones

- **q11 (Tabla 2), respuesta parcial.**
  - TableFormer juntó las filas Transport y Network y puso los ataques de la capa física en esa fila, así que en el
    chunk la fila "Physical" no tiene ataques. El agente da 2 de los 3.
  - Probamos dos arreglos. Con `do_cell_matching=False` se rompían otras filas y la Tabla 3. Agregando las filas
    linealizadas desde el texto del PDF, q11 quedaba bien, pero q12 empezó a fallar y la recuperación bajó a 0.94
    en Hit@1.
  - Revertimos los dos.
- **q15 (Fig. 4), respuesta incorrecta.**
  - El VLM describe al revés la dirección de las flechas del "IoT Integration Hub", así que el agente da los
    elementos de arriba en lugar de los de abajo.
  - Probamos dos prompts de figuras y nos quedamos con el que transcribe todas las etiquetas.
- **Seguimiento de conversación con un modelo de 4B.** Depende de que el LLM reescriba bien la pregunta
  ("¿y para qué tipo de dispositivos es adecuado?" → "…adecuado MQTT?"). Funciona en las pruebas, pero es la parte
  más frágil del sistema.
- **Orden de lectura de Docling.** En el PDF de dos columnas el orden de lectura falla y Docling no tiene un
  parámetro para corregirlo. La sección por numeración lo mitiga. Además, tablas y figuras toman la sección del
  último encabezado anterior en ese orden, no la que las cita.
- **El juez es indulgente en faithfulness** (sección 8): un 7B da "sí" con argumentos que no están en el chunk.
- **La regla de citas es por sección.** En secciones con varios chunks (por ejemplo q03) cuenta como correcta
  aunque el chunk citado no sea el que tiene el dato.
- **Evaluación pequeña.** Con 16 preguntas con respuesta, cada una vale 6 puntos porcentuales.

## 16. Contribuciones

| Integrante      | Contribuciones                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                           |
| --------------- | ---------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------- |
| Maria Quetzalli | Infraestructura (`docker-compose.yml` con healthchecks, nginx como proxy, `.env.example`), modelos nativos en Mac (Ollama y vLLM con vllm-metal, `start_models.sh`, `start_all.sh`), ingesta Docling (`ingest/ingest.py`), índice híbrido en OpenSearch y búsqueda `hybrid_mixed` con RRF, agente Pydantic AI con validación de citas, FastAPI con `/ask` y `/admin`, caché e historial en Redis, persistencia en PostgreSQL, ngrok con dominio fijo, scripts `eval_retrieval.py`, `eval_answers.py` (LLM como juez) y `bench_cache.py`. |
| Diego Castro    | Consumo de PDFs por medio de Docling, procesamiento de imagenes por medio de Qwen, desarrollo de front end, panel de usuario y panel de administrador, planteamiento de preguntas para evaluar las respuestas y revisión manual de respuestas para corroborar la validez del modelo                                                                                                                                                                                                                                                      |
