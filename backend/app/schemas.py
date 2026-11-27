"""Contratos estables del proyecto (Bloque 0).

El frontend, la ingesta y la API dependen de estas clases.
No cambiarlas sin avisar al equipo.
"""

from typing import Literal
from uuid import UUID

from pydantic import BaseModel, Field

ChunkKind = Literal["text", "table", "figure"]


class Chunk(BaseModel):
    """Fragmento del paper tal como se indexa en OpenSearch y se devuelve al recuperar."""

    id: str
    text: str
    section: str  # " / ".join(meta.headings); "References" para la bibliografía
    page: int  # primer prov.page_no del fragmento (empieza en 1)
    kind: ChunkKind
    caption: str | None = None  # solo tablas y figuras
    score: float = 0.0  # puntaje de la recuperación (BM25, coseno o RRF)


class Citation(BaseModel):
    """Referencia a un chunk que respalda la respuesta."""

    section: str
    page: int
    chunk_id: str
    kind: ChunkKind


class Answer(BaseModel):
    """Salida tipada del agente (output_type de Pydantic AI)."""

    answer: str
    citations: list[Citation] = Field(default_factory=list)
    found_in_paper: bool


class AskRequest(BaseModel):
    """Cuerpo de POST /ask."""

    question: str = Field(min_length=1, max_length=2000)
    session_id: UUID | None = None  # si falta, la API crea una conversación nueva


class AskResponse(BaseModel):
    """Respuesta de POST /ask."""

    answer: Answer
    session_id: UUID
    latency_ms: int
    cache_hit: bool
    run_id: UUID
