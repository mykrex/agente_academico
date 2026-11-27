-- Esquema de PostgreSQL del Agente Académico.
-- Se ejecuta una sola vez, cuando el volumen pgdata está vacío
-- (montado en /docker-entrypoint-initdb.d/ del contenedor de postgres).
-- gen_random_uuid() viene incluido desde PostgreSQL 13.

CREATE TABLE IF NOT EXISTS conversations (
    id          uuid PRIMARY KEY DEFAULT gen_random_uuid(),
    created_at  timestamptz NOT NULL DEFAULT now(),
    last_seen   timestamptz NOT NULL DEFAULT now()
);

CREATE TABLE IF NOT EXISTS messages (
    id               uuid PRIMARY KEY DEFAULT gen_random_uuid(),
    conversation_id  uuid NOT NULL REFERENCES conversations(id) ON DELETE CASCADE,
    role             text NOT NULL CHECK (role IN ('user', 'assistant')),
    content          text NOT NULL,
    created_at       timestamptz NOT NULL DEFAULT now()
);

CREATE TABLE IF NOT EXISTS runs (
    id                   uuid PRIMARY KEY DEFAULT gen_random_uuid(),
    conversation_id      uuid NULL REFERENCES conversations(id) ON DELETE SET NULL,
    question             text NOT NULL,
    answer               text,
    found_in_paper       boolean,
    input_tokens         integer,
    output_tokens        integer,
    latency_ms           integer,
    retrieval_ms         integer,
    llm_ms               integer,
    cache_hit            boolean NOT NULL DEFAULT false,
    model                text,
    embed_model          text,
    retrieved_chunk_ids  text[],
    error                text,
    created_at           timestamptz NOT NULL DEFAULT now()
);

CREATE INDEX IF NOT EXISTS idx_runs_created_at ON runs (created_at);
CREATE INDEX IF NOT EXISTS idx_messages_conversation_created ON messages (conversation_id, created_at);

-- Documentación del esquema (visible con \d+ en psql)
COMMENT ON TABLE conversations IS 'Una sesión de chat; su id es el session_id que recibe el frontend.';
COMMENT ON TABLE messages IS 'Turnos de una conversación (pregunta del usuario y respuesta del asistente).';
COMMENT ON TABLE runs IS 'Una ejecución de /ask con sus métricas; fuente de datos de /admin.';
COMMENT ON COLUMN runs.latency_ms IS 'Tiempo total de /ask, de punta a punta.';
COMMENT ON COLUMN runs.retrieval_ms IS 'Tiempo de la búsqueda híbrida (embedding + OpenSearch).';
COMMENT ON COLUMN runs.llm_ms IS 'Tiempo del agente / LLM.';
COMMENT ON COLUMN runs.cache_hit IS 'true si la respuesta salió de la caché de Redis.';
COMMENT ON COLUMN runs.retrieved_chunk_ids IS 'ids de los chunks que devolvió search_paper.';
COMMENT ON COLUMN runs.error IS 'NULL si la ejecución terminó bien; si no, el mensaje de error.';
