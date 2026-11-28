"""Resumen de data/chunks.jsonl. Solo stdlib.

Uso:  python3 scripts/inspect_chunks.py [ruta]   (por defecto data/chunks.jsonl)
"""

import json
import sys
from collections import Counter
from pathlib import Path

MAX_TOKENS = 512


def short(text: str, n: int = 300) -> str:
    text = " ".join(text.split())
    return text if len(text) <= n else text[:n] + "…"


def main() -> None:
    path = Path(sys.argv[1] if len(sys.argv) > 1 else Path(__file__).parent.parent / "data/chunks.jsonl")
    chunks = [json.loads(line) for line in path.read_text(encoding="utf-8").splitlines() if line.strip()]

    kinds = Counter(c["kind"] for c in chunks)
    no_section = [c["id"] for c in chunks if not c.get("section")]
    no_page = [c["id"] for c in chunks if not c.get("page")]
    longest = max(chunks, key=lambda c: c["tokens"])
    over = [c["id"] for c in chunks if c["tokens"] > MAX_TOKENS]
    ids = Counter(c["id"] for c in chunks)
    sections = Counter(c["section"] for c in chunks)

    print(f"Archivo: {path}")
    print(f"Total de chunks: {len(chunks)}")
    print(f"Por kind: {dict(kinds)}")
    print(f"Sin section: {len(no_section)}   Sin page: {len(no_page)}")
    print(f"Ids duplicados: {sum(1 for n in ids.values() if n > 1)}")
    print(f"Chunk más largo: {longest['tokens']} tokens ({longest['id']}, {longest['kind']}, p.{longest['page']})")
    print(f"Chunks > {MAX_TOKENS} tokens: {len(over)} {over if over else ''}")
    print(f"Referencias (is_reference): {sum(1 for c in chunks if c.get('is_reference'))}")
    print(f"Portada (is_front_matter): {sum(1 for c in chunks if c.get('is_front_matter'))}")
    print(f"\nSecciones distintas ({len(sections)}):  [P] = portada, [R] = referencias")
    flags = {c["section"]: "[P]" if c.get("is_front_matter") else "[R]" if c.get("is_reference") else "   " for c in chunks}
    for section, n in sections.items():
        print(f"  {n:3d} {flags[section]} {section}")

    print("\nTablas y figuras (pie, página, # de chunks):")
    groups: dict[tuple, list] = {}
    for c in chunks:
        if c["kind"] != "text":
            groups.setdefault((c["kind"], c.get("caption") or f"(sin pie) {c['id']}"), []).append(c)
    for (kind, caption), parts in groups.items():
        tokens = "+".join(str(p["tokens"]) for p in parts)
        print(f"  {kind:6s} p.{parts[0]['page']:<3d} {len(parts)} chunk(s) [{tokens} tokens]  {short(caption, 90)}")

    for kind in ("text", "table", "figure"):
        candidates = [c for c in chunks if c["kind"] == kind and not c.get("is_reference") and not c.get("is_front_matter")]
        # ejemplo representativo: el primero con cuerpo (≥100 tokens), no la línea suelta de la portada
        example = next((c for c in candidates if c["tokens"] >= 100), candidates[0] if candidates else None)
        print(f"\n--- Ejemplo kind={kind} ---")
        if example is None:
            print("  (ninguno)")
            continue
        print(f"  id={example['id']}  page={example['page']}  tokens={example['tokens']}")
        print(f"  section={example['section']}")
        if example.get("caption"):
            print(f"  caption={short(example['caption'], 200)}")
        print(f"  text={short(example['text'], 600)}")


if __name__ == "__main__":
    main()
