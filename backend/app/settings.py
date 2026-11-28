"""Configuración de la API. Todo viene de variables de entorno (ver .env.example)."""

from pydantic_settings import BaseSettings


class Settings(BaseSettings):
    # Datos
    database_url: str
    redis_url: str = "redis://redis:6379/0"
    opensearch_url: str = "http://opensearch:9200"
    opensearch_index: str = "paper_chunks"

    # Modelos (nativos en el host)
    ollama_base_url: str = "http://host.docker.internal:11434/v1"
    llm_model: str = "nemotron-3-nano:4b"
    llm_thinking: bool = True  # modo "thinking" de nemotron (ver CLAUDE.md, Bloque 5)
    llm_timeout_seconds: float = 120  # tope de una respuesta completa del agente
    embed_base_url: str = "http://host.docker.internal:8001/v1"
    embed_model: str = "Qwen/Qwen3-Embedding-0.6B"
    embed_dim: int = 1024

    # Comportamiento
    top_k: int = 5
    cache_ttl_seconds: int = 86400  # embeddings de consultas
    answer_cache_ttl_seconds: int = 600  # respuestas de primer turno
    session_ttl_seconds: int = 86400  # historial de la sesión en Redis
    history_messages: int = 6  # últimos mensajes que se pasan como message_history
    rate_limit_per_minute: int = 30
    admin_token: str


settings = Settings()
