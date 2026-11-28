"""Ingesta one-shot: PDF → chunks → embeddings → OpenSearch.

Etapas:
  1. parse    Docling convierte el PDF; HybridChunker parte el texto; las tablas se arman aparte.
  2. figures  Cada figura con pie se describe con qwen2.5vl:7b (Ollama en el host).
  3. embed    vLLM /v1/embeddings (Qwen3-Embedding-0.6B) en lotes.
  4. index    Índice híbrido en OpenSearch: text (BM25) + knn_vector (HNSW, cosinesimil).

Corre al hacer `docker compose up` y termina. Si el índice ya existe se la salta,
salvo que FORCE_REINGEST=true. Salida para inspección: data/chunks.jsonl y data/figures/.
"""

import base64
import hashlib
import json
import re
import time
from functools import cache
from pathlib import Path

import pypdfium2 as pdfium  # viene con docling; se usa para leer pies de tabla que Docling no vinculó
import requests
from docling.chunking import HybridChunker
from docling.datamodel.base_models import InputFormat
from docling.datamodel.pipeline_options import LayoutObjectDetectionOptions, PdfPipelineOptions
from docling.document_converter import DocumentConverter, PdfFormatOption
from docling_core.transforms.chunker.tokenizer.huggingface import HuggingFaceTokenizer
from docling_core.types.doc import ContentLayer, DocItemLabel, DoclingDocument, SectionHeaderItem
from opensearchpy import OpenSearch, helpers
from pydantic_settings import BaseSettings
from transformers import AutoTokenizer

from schemas import Chunk  # contrato compartido (copiado de backend/app/schemas.py)


class Settings(BaseSettings):
    opensearch_url: str = "http://opensearch:9200"
    opensearch_index: str = "paper_chunks"
    embed_base_url: str = "http://host.docker.internal:8001/v1"
    embed_model: str = "Qwen/Qwen3-Embedding-0.6B"
    embed_dim: int = 1024
    ollama_base_url: str = "http://host.docker.internal:11434/v1"
    vlm_model: str = "qwen2.5vl:7b"
    force_reingest: bool = False
    layout_preset: str = "layout_heron_default"
    paper_path: Path = Path("/data/paper.pdf")
    chunks_path: Path = Path("/data/chunks.jsonl")
    figures_dir: Path = Path("/data/figures")
    max_tokens: int = 512  # tope duro por chunk (sección + texto), contado con el tokenizer de embeddings


settings = Settings()

CHUNKER_MAX_TOKENS = 448  # < 512: deja margen para la ruta de sección completa que se agrega al embeber
MIN_FIGURE_SIDE_PT = 100  # descarta íconos/logos (ORCID, crossmark, Elsevier miden ≤ 72 pt)
EMBED_BATCH = 16
REFERENCE_TITLES = {"references", "bibliography", "referencias"}
FRONT_MATTER = "Front matter"  # sección de lo que va antes del primer encabezado
CAPTION_STRIP_PT = 22  # alto de la franja encima de una tabla donde se busca su pie ("Table N" + título)
TABLE_CAPTION = re.compile(r"^Table\s+\d+\b")
CONTACT_FOOTNOTE = re.compile(r"corresponding author|e-?mail", re.IGNORECASE)
FIGURE_PROMPT = """This figure comes from a scientific article. Its caption is:
"{caption}"
Describe it so that someone who cannot see it can answer questions about it. Write plain English text in three parts:
Labels: every text label visible in the figure, exactly as written, separated by commas. Do not skip any.
Layout: where the elements are placed (top, bottom, left, right, center), and the arrows or lines between them,
written as "A -> B" in the direction of the arrow; for example, which elements are below or above a central element.
Summary: the type of figure and its main takeaway, in one or two sentences.
Only describe what is visible; do not speculate. At most 220 words."""


# ---------------------------------------------------------------- utilidades


@cache
def get_tokenizer():
    return AutoTokenizer.from_pretrained(settings.embed_model)


def count_tokens(text: str) -> int:
    return len(get_tokenizer().encode(text, add_special_tokens=False))


def embed_input(section: str, text: str) -> str:
    """Texto del pasaje que se embebe (sin prefijo: la model card de Qwen3 solo lo pide en la consulta)."""
    return f"{section}\n{text}"


MD_LINK = re.compile(r"\[((?:[^\[\]]|\[[^\[\]]*\])*)\]\(https?://[^)\s]*\)")


def clean_text(text: str) -> str:
    """Quita los guiones suaves del PDF ("com­ parison" → "comparison") y las URLs de los links
    markdown ("[texto](http://refhub...)" → "texto"): en las referencias solo sumaban tokens."""
    text = MD_LINK.sub(r"\1", text)
    return re.sub(r"­\s*", "", text).strip()


def compact_table_row(line: str) -> str:
    """'| a     |   b  |' → '| a | b |' y el separador de cientos de guiones → '|---|---|'."""
    cells = [cell.strip() for cell in line.strip().strip("|").split("|")]
    if all(re.fullmatch(r":?-+:?", cell) for cell in cells):
        return "|" + "---|" * len(cells)
    return "| " + " | ".join(cells) + " |"


def make_record(kind: str, text: str, section: str, page: int, caption: str | None = None, id_key: str | None = None) -> dict:
    """Chunk validado con el contrato + metadatos extra para el índice."""
    key = id_key if id_key is not None else text
    chunk_id = "c-" + hashlib.sha1(f"{kind}|{page}|{key}".encode()).hexdigest()[:12]
    chunk = Chunk(id=chunk_id, text=text, section=section, page=page, kind=kind, caption=caption)
    last = re.sub(r"^[\d.]+\s*", "", section.split(" / ")[-1]).strip().lower()
    return {
        **chunk.model_dump(exclude={"score"}),
        "tokens": count_tokens(embed_input(section, text)),
        "is_reference": last in REFERENCE_TITLES,
        "is_front_matter": False,  # lo marca main() con las secciones de portada
    }


def pack_greedy(head: str, parts: list[str], sep: str, section: str, limit: int) -> list[str]:
    """Agrupa `parts` en textos `head + parts` de hasta `limit` tokens (head se repite en cada uno)."""
    texts, current = [], []
    for part in parts:
        candidate = head + sep.join(current + [part])
        if current and count_tokens(embed_input(section, candidate)) > limit:
            texts.append(head + sep.join(current))
            current = []
        current.append(part)
    if current:
        texts.append(head + sep.join(current))
    return texts


def pack(head: str, parts: list[str], sep: str, section: str) -> list[str]:
    """Como pack_greedy con max_tokens, pero si hay que partir, los pedazos quedan parejos
    (p. ej. 330 + 330 en vez de 492 + 167): se busca el límite más chico que da el mismo número."""
    texts = pack_greedy(head, parts, sep, section, settings.max_tokens)
    if len(texts) == 1:
        return texts
    low, high = 1, settings.max_tokens
    while low < high:
        mid = (low + high) // 2
        if len(pack_greedy(head, parts, sep, section, mid)) <= len(texts):
            high = mid
        else:
            low = mid + 1
    return pack_greedy(head, parts, sep, section, low)


# ---------------------------------------------------------------- secciones


NUMBERED = re.compile(r"^(\d+(?:\.\d+)*)\.?\s+\S")


def clean_heading(title: str) -> str:
    title = " ".join(title.split())
    if re.fullmatch(r"(?:[A-Za-z] )+[A-Za-z]", title):  # "A B S T R A C T" → "Abstract"
        title = title.replace(" ", "").capitalize()
    return title


def heading_number(title: str) -> str | None:
    match = NUMBERED.match(title)
    return match.group(1) if match else None


def section_resolver(doc: DoclingDocument):
    """Devuelve (resolve, front_sections).

    resolve: encabezado → ruta "3. Results / 3.1. ...". Docling entrega todos los encabezados al
    mismo nivel y el orden de lectura puede fallar en PDFs de dos columnas, así que la jerarquía se
    reconstruye con la numeración ("3.1" → padre "3"), no con el orden. Si un encabezado no tiene
    número (o no se encuentra su padre) se usa tal cual.

    front_sections: portada = encabezados sin número antes del primer encabezado numerado
    (nombre de la revista, título del artículo con autores y afiliaciones, "Article info"), salvo
    el Abstract, que sí es contenido. Sus chunks se marcan is_front_matter para filtrarlos.
    """
    titles, front, seen_numbered = {}, {FRONT_MATTER}, False
    for item, _ in doc.iterate_items():
        if isinstance(item, SectionHeaderItem):
            title = clean_heading(item.text)
            number = heading_number(title)
            if number and number not in titles:
                titles[number] = title
            seen_numbered = seen_numbered or number is not None
            if not seen_numbered and title.lower() != "abstract":
                front.add(title)

    def resolve(heading: str | None) -> str:
        if not heading:
            return FRONT_MATTER
        title = clean_heading(heading)
        number = heading_number(title)
        if number is None:
            return title
        parts = number.split(".")
        parents = [titles.get(".".join(parts[:i])) for i in range(1, len(parts))]
        return " / ".join([p for p in parents if p] + [title])

    return resolve, front


def heading_of_items(doc: DoclingDocument) -> dict[str, str | None]:
    """self_ref de cada item → último encabezado visto antes de él (para tablas y figuras)."""
    current, result = None, {}
    for item, _ in doc.iterate_items():
        if isinstance(item, SectionHeaderItem):
            current = item.text
        else:
            result[item.self_ref] = current
    return result


# ---------------------------------------------------------------- 1. parse


def parse() -> DoclingDocument:
    options = PdfPipelineOptions(
        do_ocr=False,  # PDF nativo: el texto ya viene en el archivo
        generate_picture_images=True,
        images_scale=2.0,
        layout_options=LayoutObjectDetectionOptions.from_preset(settings.layout_preset),
    )
    converter = DocumentConverter(format_options={InputFormat.PDF: PdfFormatOption(pipeline_options=options)})
    return converter.convert(settings.paper_path).document


def recover_table_captions(doc: DoclingDocument) -> dict[str, str]:
    """Pies de tabla que Docling no vinculó → {self_ref de la tabla: pie}.

    En algunas tablas Docling parte el pie en "Table 2" (caption suelto) + el título (texto suelto, o
    pegado a un párrafo vecino) y no lo asocia a la tabla. Para esas se lee del PDF el texto de la
    franja justo encima de la tabla (donde va el pie) y se acepta solo si empieza con "Table N".
    Los pedazos sueltos del pie se sacan del flujo de texto para que no queden en los chunks de texto.
    """
    pdf = pdfium.PdfDocument(settings.paper_path)
    recovered = {}
    for table in doc.tables:
        if table.captions or not table.prov:
            continue
        page, box = table.prov[0].page_no, table.prov[0].bbox  # coordenadas PDF (origen abajo a la izq.)
        strip = pdf[page - 1].get_textpage().get_text_bounded(left=box.l - 3, bottom=box.t, right=box.r, top=box.t + CAPTION_STRIP_PT)
        caption = clean_text(" ".join(strip.split()))
        match = TABLE_CAPTION.match(caption)
        if not match:
            print(f"  tabla sin pie p.{page} (no se encontró 'Table N' encima)")
            continue
        recovered[table.self_ref] = caption
        label, title = match.group(0), caption[match.end() :].strip()
        for item in doc.texts:
            if item.parent and item.parent.cref.startswith(("#/tables", "#/pictures")):
                continue  # pie ya vinculado a otra tabla/figura (puede tener el mismo título)
            if page not in {p.page_no for p in item.prov}:
                continue
            if item.text.strip() in {label, title, caption}:
                item.content_layer = ContentLayer.FURNITURE
            elif title and title in item.text:
                item.text = item.text.replace(title, "", 1).strip()
    pdf.close()
    return recovered


def text_only_copy(doc: DoclingDocument) -> DoclingDocument:
    """Copia del documento sin tablas ni figuras (ni sus pies) ni notas de contacto.

    El chunker solo recorre la capa BODY; al pasar tablas y figuras a FURNITURE no se mezclan con el
    texto vecino (merge_peers las juntaba) ni se duplican sus pies: van en sus propios chunks.
    Las notas al pie "Corresponding author" / "E-mail addresses" de la portada se colaban en el
    primer chunk de la Introducción; no aportan contenido y se quitan.
    """
    copy = doc.model_copy(deep=True)

    def hide(item):
        item.content_layer = ContentLayer.FURNITURE
        for ref in [*getattr(item, "captions", []), *item.children]:
            hide(ref.resolve(copy))

    for item in [*copy.tables, *copy.pictures]:
        hide(item)
    for item in copy.texts:
        if item.label == DocItemLabel.FOOTNOTE and CONTACT_FOOTNOTE.search(item.text):
            item.content_layer = ContentLayer.FURNITURE
    return copy


def text_chunks(doc: DoclingDocument, resolve) -> list[dict]:
    tokenizer = HuggingFaceTokenizer(tokenizer=get_tokenizer(), max_tokens=CHUNKER_MAX_TOKENS)
    chunker = HybridChunker(tokenizer=tokenizer)
    records = []
    for chunk in chunker.chunk(dl_doc=text_only_copy(doc)):
        text = clean_text(chunk.text)
        page = next((p.page_no for item in chunk.meta.doc_items for p in item.prov), None)
        if not text or page is None:
            continue
        heading = chunk.meta.headings[-1] if chunk.meta.headings else None
        records.append(make_record("text", text, resolve(heading), page))
    return records


def table_chunks(doc: DoclingDocument, resolve, heading_of: dict, recovered_captions: dict) -> list[dict]:
    """Cada tabla es su propio chunk en markdown compacto; si no cabe, se parte por filas repitiendo el encabezado."""
    records = []
    for table in doc.tables:
        # export_to_markdown ya antepone el pie: nos quedamos solo con las filas "|" y lo agregamos una vez.
        # Docling rellena las celdas con espacios y guiones hasta el ancho de la columna: se compactan.
        markdown = table.export_to_markdown(doc=doc)
        lines = [compact_table_row(line) for line in markdown.splitlines() if line.startswith("|")]
        if len(lines) < 3:
            continue
        caption = clean_text(table.caption_text(doc)) or recovered_captions.get(table.self_ref)
        section = resolve(heading_of.get(table.self_ref))
        head = (f"{caption}\n\n" if caption else "") + "\n".join(lines[:2]) + "\n"
        for text in pack(head, lines[2:], "\n", section):
            records.append(make_record("table", text, section, table.prov[0].page_no, caption))
    return records


# ---------------------------------------------------------------- 2. figures


def describe_figure(image_path: Path, caption: str, unload: bool) -> str:
    image_b64 = base64.b64encode(image_path.read_bytes()).decode()
    response = requests.post(
        f"{settings.ollama_base_url.rstrip('/').removesuffix('/v1')}/api/chat",
        json={
            "model": settings.vlm_model,
            "stream": False,
            "messages": [{"role": "user", "content": FIGURE_PROMPT.format(caption=caption), "images": [image_b64]}],
            "options": {"temperature": 0, "seed": 42, "num_predict": 1024, "num_ctx": 8192},
            "keep_alive": 0 if unload else "5m",  # tras la última figura se libera la RAM del VLM
        },
        timeout=300,
    )
    response.raise_for_status()
    data = response.json()
    if data.get("done_reason") == "length":
        print(f"  ⚠ descripción cortada por num_predict: {image_path.name}")
    return " ".join(data["message"]["content"].split())


def figure_chunks(doc: DoclingDocument, resolve, heading_of: dict) -> list[dict]:
    """Solo figuras con pie y tamaño razonable; texto = pie + descripción del VLM."""
    figures = []
    for picture in doc.pictures:
        caption = clean_text(picture.caption_text(doc))
        bbox = picture.prov[0].bbox
        page = picture.prov[0].page_no
        if not caption:
            print(f"  descartada (sin pie) p.{page} {bbox.width:.0f}x{bbox.height:.0f} pt")
        elif max(bbox.width, bbox.height) < MIN_FIGURE_SIDE_PT:
            print(f"  descartada (muy chica) p.{page} {bbox.width:.0f}x{bbox.height:.0f} pt: {caption[:40]}")
        else:
            figures.append((picture, caption))

    settings.figures_dir.mkdir(parents=True, exist_ok=True)
    for old in settings.figures_dir.glob("p*_*.png"):  # PNGs de una ingesta anterior
        old.unlink()
    records = []
    for i, (picture, caption) in enumerate(figures):
        page = picture.prov[0].page_no
        section = resolve(heading_of.get(picture.self_ref))
        image_path = settings.figures_dir / f"p{page}_{i + 1}.png"
        picture.get_image(doc).save(image_path)
        t = time.time()
        description = describe_figure(image_path, caption, unload=(i == len(figures) - 1))
        print(f"  {caption[:50]}… ({time.time() - t:.0f}s, {len(description.split())} palabras)")
        sentences = re.split(r"(?<=[.!?])\s+", description)
        for text in pack(f"{caption}\n\n", sentences, " ", section):
            # id por pie (no por descripción): estable aunque el VLM redacte distinto
            records.append(make_record("figure", text, section, page, caption, id_key=caption))
    return records


# ---------------------------------------------------------------- 3. embed


def embed(records: list[dict]) -> list[list[float]]:
    inputs = [embed_input(r["section"], r["text"]) for r in records]
    vectors = []
    for start in range(0, len(inputs), EMBED_BATCH):
        response = requests.post(
            f"{settings.embed_base_url}/embeddings",
            json={"model": settings.embed_model, "input": inputs[start : start + EMBED_BATCH]},
            timeout=120,
        )
        response.raise_for_status()
        data = sorted(response.json()["data"], key=lambda d: d["index"])
        vectors.extend(d["embedding"] for d in data)
    wrong = {len(v) for v in vectors} - {settings.embed_dim}
    if wrong:
        raise ValueError(f"Dimensión inesperada {wrong}; EMBED_DIM={settings.embed_dim}")
    return vectors


# ---------------------------------------------------------------- 4. index


def index_body() -> dict:
    """Mapping del índice (documentado en docs/indice_opensearch.md)."""
    return {
        "settings": {"index": {"knn": True, "number_of_shards": 1, "number_of_replicas": 0}},
        "mappings": {
            "properties": {
                "id": {"type": "keyword"},
                "text": {"type": "text", "analyzer": "english"},
                "section": {"type": "text", "analyzer": "english", "fields": {"raw": {"type": "keyword"}}},
                "page": {"type": "integer"},
                "kind": {"type": "keyword"},
                "caption": {"type": "text", "analyzer": "english"},
                "tokens": {"type": "integer"},
                "is_reference": {"type": "boolean"},
                "is_front_matter": {"type": "boolean"},
                "embedding": {
                    "type": "knn_vector",
                    "dimension": settings.embed_dim,
                    "method": {
                        "name": "hnsw",
                        "space_type": "cosinesimil",
                        "engine": "lucene",
                        "parameters": {"m": 16, "ef_construction": 100},
                    },
                },
            }
        },
    }


def index(client: OpenSearch, records: list[dict], vectors: list[list[float]]) -> int:
    name = settings.opensearch_index
    if client.indices.exists(index=name):
        client.indices.delete(index=name)
    client.indices.create(index=name, body=index_body())
    actions = ({"_index": name, "_id": r["id"], "_source": {**r, "embedding": v}} for r, v in zip(records, vectors))
    helpers.bulk(client, actions)
    client.indices.refresh(index=name)
    return client.count(index=name)["count"]


# ---------------------------------------------------------------- main


def check_models() -> None:
    """Falla pronto (con un mensaje claro) si los modelos del host no están arriba."""
    try:
        models = requests.get(f"{settings.embed_base_url}/models", timeout=5).json()
        tags = requests.get(f"{settings.ollama_base_url.rstrip('/').removesuffix('/v1')}/api/tags", timeout=5).json()
    except requests.RequestException as e:
        raise SystemExit(f"Modelos del host no disponibles ({e}). Corre ./scripts/start_models.sh") from e
    if settings.embed_model not in [m["id"] for m in models["data"]]:
        raise SystemExit(f"vLLM no está sirviendo {settings.embed_model}")
    if settings.vlm_model not in [m["name"] for m in tags["models"]]:
        raise SystemExit(f"Ollama no tiene {settings.vlm_model} (ollama pull {settings.vlm_model})")


def unique_ids(records: list[dict]) -> None:
    seen: dict[str, int] = {}
    for r in records:
        seen[r["id"]] = seen.get(r["id"], 0) + 1
        if seen[r["id"]] > 1:
            r["id"] = f"{r['id']}-{seen[r['id']]}"


def main() -> None:
    client = OpenSearch(hosts=[settings.opensearch_url], timeout=60)
    if client.indices.exists(index=settings.opensearch_index) and not settings.force_reingest:
        print(f"El índice '{settings.opensearch_index}' ya existe: se salta la ingesta (FORCE_REINGEST=true para rehacerla).")
        return
    check_models()
    start = time.time()

    print(f"[1/4] parse: {settings.paper_path} (layout {settings.layout_preset})")
    doc = parse()
    recovered = recover_table_captions(doc)  # antes de partir el texto: saca del flujo los pies sueltos
    (resolve, front_sections), heading_of = section_resolver(doc), heading_of_items(doc)
    records = text_chunks(doc, resolve) + table_chunks(doc, resolve, heading_of, recovered)
    print(f"  {len(doc.pages)} páginas → {len(records)} chunks de texto/tabla ({time.time() - start:.0f}s)")
    print(f"  pies de tabla recuperados del PDF: {len(recovered)}")

    print(f"[2/4] figures: {settings.vlm_model}")
    records += figure_chunks(doc, resolve, heading_of)
    records.sort(key=lambda r: r["page"])  # orden estable por página, para leer el JSONL
    unique_ids(records)
    for r in records:
        r["is_front_matter"] = r["section"] in front_sections
    print(f"  portada (is_front_matter): {sorted(front_sections)}")

    too_long = [(r["id"], r["tokens"]) for r in records if r["tokens"] > settings.max_tokens]
    if too_long:
        raise SystemExit(f"Chunks > {settings.max_tokens} tokens: {too_long}")
    with settings.chunks_path.open("w", encoding="utf-8") as f:
        for r in records:
            f.write(json.dumps(r, ensure_ascii=False) + "\n")
    print(f"  {len(records)} chunks → {settings.chunks_path}")

    print(f"[3/4] embed: {settings.embed_model}")
    vectors = embed(records)

    print(f"[4/4] index: {settings.opensearch_index}")
    count = index(client, records, vectors)
    if count != len(records):
        raise SystemExit(f"Se indexaron {count} de {len(records)} chunks")
    kinds = {k: sum(r["kind"] == k for r in records) for k in ("text", "table", "figure")}
    print(f"Listo: {count} chunks indexados {kinds} en {time.time() - start:.0f}s")


if __name__ == "__main__":
    main()
