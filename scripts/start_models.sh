#!/usr/bin/env bash
# Arranca los modelos NATIVOS en el host (GPU Metal), fuera de Docker:
#   - Ollama :11434  -> LLM generador (nemotron-3-nano:4b) + VLM de la ingesta (qwen2.5vl:7b)
#   - vLLM   :8001   -> embeddings (/v1/embeddings) con el plugin vllm-metal
# Docker en macOS no tiene acceso a Metal, por eso estos dos no van en el compose.
#
# Uso:  ./scripts/start_models.sh        (deténlos con ./scripts/start_models.sh stop)
set -euo pipefail

LLM_MODEL="${LLM_MODEL:-nemotron-3-nano:4b}"
VLM_MODEL="${VLM_MODEL:-qwen2.5vl:7b}"
EMBED_MODEL="${EMBED_MODEL:-Qwen/Qwen3-Embedding-0.6B}"
EMBED_PORT="${EMBED_PORT:-8001}"
EMBED_MAX_LEN="${EMBED_MAX_LEN:-1024}"          # chunks de ~512 tokens + instrucción de la consulta
OLLAMA_CTX="${OLLAMA_CONTEXT_LENGTH:-8192}"      # el default en esta Mac es 4096: no caben 5 chunks + historial
VLLM_VENV="${VLLM_METAL_VENV:-$HOME/.venv-vllm-metal}"

ROOT="$(cd "$(dirname "$0")/.." && pwd)"
LOG_DIR="$ROOT/logs"
mkdir -p "$LOG_DIR"

if [[ "${1:-}" == "stop" ]]; then
  pkill -f "vllm serve $EMBED_MODEL" && echo "vLLM detenido." || echo "vLLM no estaba corriendo."
  exit 0
fi

wait_for() {  # wait_for <url> <nombre> <segundos>
  for _ in $(seq 1 "$3"); do
    curl -sf "$1" >/dev/null && { echo "✓ $2 listo"; return 0; }
    sleep 1
  done
  echo "✗ $2 no respondió en $3 s (revisa $LOG_DIR)"; return 1
}

# --- Ollama ---------------------------------------------------------------
if curl -sf localhost:11434/api/version >/dev/null; then
  echo "✓ Ollama ya está corriendo."
  echo "  Aviso: si es la app de Ollama, no hereda OLLAMA_CONTEXT_LENGTH de este script."
  echo "  Súbelo a $OLLAMA_CTX en Ollama > Settings > Context length, o cierra la app y vuelve a correr este script."
else
  echo "Arrancando 'ollama serve' (contexto $OLLAMA_CTX)..."
  OLLAMA_CONTEXT_LENGTH="$OLLAMA_CTX" nohup ollama serve > "$LOG_DIR/ollama.log" 2>&1 &
  wait_for localhost:11434/api/version "Ollama" 30
fi

for m in "$LLM_MODEL" "$VLM_MODEL"; do
  ollama list | awk 'NR>1 {print $1}' | grep -qx "$m" || ollama pull "$m"
done
echo "✓ Modelos de Ollama: $LLM_MODEL, $VLM_MODEL"

# --- vLLM (embeddings) ----------------------------------------------------
if curl -sf "localhost:$EMBED_PORT/health" >/dev/null; then
  echo "✓ vLLM ya está corriendo en :$EMBED_PORT."
else
  [[ -x "$VLLM_VENV/bin/vllm" ]] || { echo "✗ No encuentro vllm-metal en $VLLM_VENV (ver README)."; exit 1; }
  echo "Arrancando vLLM con $EMBED_MODEL en :$EMBED_PORT (log: $LOG_DIR/vllm.log)..."
  VLLM_ENABLE_V1_MULTIPROCESSING=0 nohup "$VLLM_VENV/bin/vllm" serve "$EMBED_MODEL" \
    --runner pooling \
    --max-model-len "$EMBED_MAX_LEN" \
    --port "$EMBED_PORT" > "$LOG_DIR/vllm.log" 2>&1 &
  wait_for "localhost:$EMBED_PORT/health" "vLLM" 300
fi
