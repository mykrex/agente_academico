#!/usr/bin/env bash
# Un solo comando para la demo:
#   1. modelos nativos en el host (Ollama + vLLM con vllm-metal) → scripts/start_models.sh
#   2. todo lo demás en Docker → docker compose up -d --build (desde infra/)
#   3. espera a que la API responda /healthz y muestra las URLs
#
# Uso:  ./scripts/start_all.sh          (detener: cd infra && docker compose down; ./scripts/start_models.sh stop)
set -euo pipefail

ROOT="$(cd "$(dirname "$0")/.." && pwd)"
cd "$ROOT"

[[ -f .env ]] || { echo "✗ Falta .env: cp .env.example .env y llena los valores <...>"; exit 1; }
[[ -f data/paper.pdf ]] || { echo "✗ Falta data/paper.pdf (ver README, sección Paper)"; exit 1; }
docker info >/dev/null 2>&1 || { echo "✗ Docker no está corriendo (abre Docker Desktop)"; exit 1; }

./scripts/start_models.sh

echo "Levantando los servicios de Docker (la primera vez construye las imágenes y corre la ingesta)..."
(cd infra && docker compose up -d --build)

echo "Esperando a la API..."
for _ in $(seq 1 180); do
  if curl -sf localhost:8000/healthz >/dev/null; then
    echo "✓ API lista: $(curl -s localhost:8000/healthz)"
    echo "  Chat:   http://localhost:8080/"
    echo "  Admin:  http://localhost:8080/admin"
    echo "  URL pública (ngrok): cd infra && docker compose logs ngrok | grep -o 'https://[^ ]*'"
    exit 0
  fi
  sleep 2
done
echo "✗ La API no respondió en 6 min. Revisa: cd infra && docker compose ps && docker compose logs ingest api"
exit 1
