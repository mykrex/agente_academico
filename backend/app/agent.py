"""Agente de Pydantic AI que responde SOLO con el artículo.

Flujo de una pregunta:
  1. El LLM (nemotron-3-nano:4b en Ollama) llama a la tool search_paper(question, query_en).
     - query_en (palabras clave en inglés que escribe el LLM) → BM25.
     - kNN usa la pregunta ORIGINAL del usuario en el primer turno (igual que en la evaluación) y
       la question autocontenida que escribió el LLM cuando hay historial ("¿y su desventaja?" →
       "¿Cuál es la desventaja de MQTT?").
  2. El LLM devuelve {answer, citations: [ids...], found_in_paper} en JSON (NativeOutput:
     Ollama lo fuerza con gramática, así que siempre es JSON válido).
  3. final_answer() arma el Answer del contrato: las citas (chunk_id, section, page, kind) se llenan
     desde los chunks que search_paper devolvió de verdad; los ids inventados se descartan.

El LLM ve ids cortos ("C1", "C2", ...) en lugar de los chunk_id reales ("c-1fae5c881f4c"): el modelo
de 4B copiaba mal los hashes (mezclaba dos ids), y con ids numéricos ("1") los confundía con las
referencias bibliográficas de las tablas ("[80]"). El código traduce el id corto al chunk real.
"""

import asyncio
import re
import time
from dataclasses import dataclass, field

from pydantic_ai import Agent, ModelRetry, NativeOutput, RunContext, UsageLimits
from pydantic_ai.exceptions import ModelAPIError, UnexpectedModelBehavior, UsageLimitExceeded
from pydantic_ai.messages import ModelMessage, ModelRequest, ModelResponse, TextPart, UserPromptPart
from pydantic_ai.models.ollama import OllamaModel
from pydantic_ai.providers.ollama import OllamaProvider

from app import retrieval
from app.schemas import Answer, Chunk, Citation
from app.settings import settings

NOT_FOUND = "No está en el artículo."
CHUNK_MARKER = re.compile(r"\s*\[(?:C\d+(?:,\s*)?)+\]")

INSTRUCTIONS = f"""You answer questions about ONE scientific article, using only the passages returned by the search_paper tool.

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
5. If the chunks do not answer the question, the answer must be exactly "{NOT_FOUND}", with found_in_paper=false
   and citations=[]. Be strict with questions that are close to the topic but not covered: for example, if the
   question asks for a percentage, a number or a fact that does not appear in the chunks, reject it; do not guess."""


@dataclass
class Deps:
    """Estado de una ejecución: la pregunta original y lo que recuperó search_paper."""

    question: str
    has_history: bool
    retrieved: dict[str, Chunk] = field(default_factory=dict)  # id corto que ve el LLM ("C1") → chunk real
    retrieval_ms: int = 0
    search_calls: int = 0
    citation_retries: int = 0


async def final_answer(ctx: RunContext[Deps], answer: str, citations: list[str], found_in_paper: bool) -> Answer:
    """Final answer to the user.

    Args:
        answer: the answer, in the language of the question (or exactly "No está en el artículo.").
        citations: ids of the chunks returned by search_paper that support the answer.
        found_in_paper: false if the returned chunks do not answer the question.
    """
    deps = ctx.deps
    if deps.search_calls == 0:
        raise ModelRetry("You must call search_paper before answering.")
    if not found_in_paper or answer.strip().startswith(NOT_FOUND.rstrip(".")):
        return Answer(answer=NOT_FOUND, citations=[], found_in_paper=False)

    valid: list[Chunk] = []
    for ref in citations:
        chunk = deps.retrieved.get(str(ref).strip().upper())
        if chunk and chunk not in valid:
            valid.append(chunk)
    if not valid:
        if deps.citation_retries == 0:  # un reintento; si vuelve a fallar, se rechaza
            deps.citation_retries += 1
            raise ModelRetry(
                f"Your answer may be fine, but citations {citations} are not chunk ids. The chunk ids are "
                f"{list(deps.retrieved)} (the \"id\" field of each chunk; numbers in brackets like [80] are "
                "bibliography references). Repeat the same answer citing the ids of the chunks that contain the "
                f'information, or answer "{NOT_FOUND}" with found_in_paper=false if none does.'
            )
        return Answer(answer=NOT_FOUND, citations=[], found_in_paper=False)

    return Answer(
        answer=CHUNK_MARKER.sub("", answer).strip(),  # quita marcas "[C1]" que a veces deja en el texto
        citations=[Citation(section=c.section, page=c.page, chunk_id=c.id, kind=c.kind) for c in valid],
        found_in_paper=True,
    )


model = OllamaModel(settings.llm_model, provider=OllamaProvider(base_url=settings.ollama_base_url))
agent = Agent(
    model,
    deps_type=Deps,
    output_type=NativeOutput(final_answer, name="answer"),
    instructions=INSTRUCTIONS,
    retries=2,  # reintentos de tool y de salida inválida (Pydantic AI le devuelve el error al LLM)
)


@agent.tool
async def search_paper(ctx: RunContext[Deps], question: str, query_en: str) -> list[dict]:
    """Search the article and return the most relevant chunks (id, section, page, kind, caption, text).

    Args:
        question: the user's question, self-contained, in the user's language.
        query_en: English search keywords for the question.
    """
    deps = ctx.deps
    # Primer turno: kNN con la pregunta original (lo medido en la evaluación). Con historial: la del LLM.
    knn_query = question.strip() if deps.has_history and question.strip() else deps.question
    start = time.perf_counter()
    chunks = await retrieval.hybrid_mixed(query_en.strip() or knn_query, knn_query)
    deps.retrieval_ms += round((time.perf_counter() - start) * 1000)
    deps.search_calls += 1
    results = []
    for chunk in chunks:
        ref = next((r for r, c in deps.retrieved.items() if c.id == chunk.id), None)
        if ref is None:  # ids cortos consecutivos entre búsquedas: "C1", "C2", ...
            ref = f"C{len(deps.retrieved) + 1}"
            deps.retrieved[ref] = chunk
        results.append({"id": ref, **chunk.model_dump(include={"section", "page", "kind", "caption", "text"})})
    return results


# ---------------------------------------------------------------- ejecución


@dataclass
class AgentResult:
    answer: Answer
    input_tokens: int
    output_tokens: int
    retrieval_ms: int
    llm_ms: int
    chunk_ids: list[str]


class AgentError(Exception):
    """Falla del agente con las métricas parciales, para registrar el run aunque falle."""

    def __init__(self, message: str, deps: Deps, elapsed_ms: int):
        super().__init__(message)
        self.retrieval_ms = deps.retrieval_ms
        self.llm_ms = max(elapsed_ms - deps.retrieval_ms, 0)
        self.chunk_ids = [c.id for c in deps.retrieved.values()]


def to_messages(history: list[dict]) -> list[ModelMessage]:
    """[{role, content}] (de Redis) → mensajes de Pydantic AI. Solo texto: los chunks no se repiten."""
    messages: list[ModelMessage] = []
    for m in history:
        if m["role"] == "user":
            messages.append(ModelRequest(parts=[UserPromptPart(content=m["content"])]))
        else:
            messages.append(ModelResponse(parts=[TextPart(content=m["content"])]))
    return messages


def model_settings(thinking: bool) -> dict:
    # max_tokens acota un razonamiento desbocado (~1 min a ~50 tokens/s); lo normal son 400–1500 tokens.
    ms = {"temperature": 0, "max_tokens": 3072, "timeout": settings.llm_timeout_seconds}
    if not thinking:  # nemotron piensa por default en Ollama; "none" lo apaga
        ms["extra_body"] = {"reasoning_effort": "none"}
    return ms


def describe_error(e: BaseException) -> str:
    if isinstance(e, TimeoutError):
        return f"Tiempo agotado: el LLM no respondió en {settings.llm_timeout_seconds:.0f} s"
    if isinstance(e, ModelAPIError):
        return f"El LLM (Ollama) no está disponible: {e}"
    if isinstance(e, UsageLimitExceeded):
        return f"Límite de uso del agente excedido: {e}"
    if isinstance(e, UnexpectedModelBehavior):
        return f"Salida inválida del LLM tras los reintentos: {e}"
    return f"{type(e).__name__}: {e}"


async def ask(question: str, history: list[dict], thinking: bool | None = None) -> AgentResult:
    deps = Deps(question=question, has_history=bool(history))
    thinking = settings.llm_thinking if thinking is None else thinking
    start = time.perf_counter()
    try:
        async with asyncio.timeout(settings.llm_timeout_seconds):
            result = await agent.run(
                question,
                deps=deps,
                message_history=to_messages(history),
                model_settings=model_settings(thinking),
                usage_limits=UsageLimits(request_limit=6, tool_calls_limit=3),
            )
    except Exception as e:
        raise AgentError(describe_error(e), deps, round((time.perf_counter() - start) * 1000)) from e

    elapsed = round((time.perf_counter() - start) * 1000)
    usage = result.usage  # en Pydantic AI 2.x es propiedad
    return AgentResult(
        answer=result.output,
        input_tokens=usage.input_tokens or 0,
        output_tokens=usage.output_tokens or 0,
        retrieval_ms=deps.retrieval_ms,
        llm_ms=max(elapsed - deps.retrieval_ms, 0),
        chunk_ids=[c.id for c in deps.retrieved.values()],
    )
