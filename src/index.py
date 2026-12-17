"""
индексация чанков в Qdrant.

Поток: .md -> chunker -> embeddings (OpenAI text-embedding-3-small, 1536) ->
upsert в Qdrant (collection product_knowledge, distance Cosine). Метаданные чанка
кладутся в payload (для фильтров MCP и ссылок на источник).

Идемпотентность: id точки = uuid5(page_id:chunk_index) (детерминирован), плюс
перед записью страницы удаляем её прежние точки по фильтру page_id — повторная
индексация не плодит дубли и не оставляет осиротевшие чанки.

Usage:
  python src/index.py <page_id> [--recreate]   # одна страница (smoke), --recreate = пересоздать коллекцию
  python src/index.py --all [--recreate]        # все .md корпуса
"""

import os
import sys
import uuid
from pathlib import Path

from dotenv import load_dotenv
from openai import OpenAI
from qdrant_client import QdrantClient
from qdrant_client.models import (Distance, FieldCondition, Filter, MatchValue,
                                   PayloadSchemaType, PointStruct, VectorParams)

sys.path.insert(0, str(Path(__file__).resolve().parent))
from chunker import (CONFLUENCE_DIR, EPIC_SLUG, _resolve_arg, chunk_file,
                     print_stats)

PROJECT_ROOT = Path(__file__).resolve().parent.parent
load_dotenv(PROJECT_ROOT / ".env")

EMBED_MODEL = "text-embedding-3-small"
EMBED_DIM = 1536
COLLECTION = "product_knowledge"
QDRANT_URL = os.getenv("QDRANT_URL", "http://localhost:6333")
BATCH = 64
UUID_NS = uuid.UUID("6f1d2c00-2e3a-4b5c-8d7e-000000000001")  # фикс. namespace для id

# поля payload, по которым будем фильтровать в MCP (search с section/domain) -> индексы
INDEX_FIELDS = {
    "page_id": PayloadSchemaType.KEYWORD,
    "domain": PayloadSchemaType.KEYWORD,
    "section": PayloadSchemaType.KEYWORD,
    "doc_type": PayloadSchemaType.KEYWORD,
    "has_table": PayloadSchemaType.BOOL,
    "has_vision": PayloadSchemaType.BOOL,
}


def get_clients():
    if not os.getenv("OPENAI_API_KEY"):
        raise SystemExit("Нет OPENAI_API_KEY в .env")
    return OpenAI(), QdrantClient(url=QDRANT_URL)


def embed_texts(oa, texts):
    """Список текстов -> список векторов (батчами)."""
    out = []
    for i in range(0, len(texts), BATCH):
        batch = texts[i:i + BATCH]
        resp = oa.embeddings.create(model=EMBED_MODEL, input=batch)
        out.extend(d.embedding for d in resp.data)
    return out


def ensure_collection(qc, recreate=False):
    exists = qc.collection_exists(COLLECTION)
    if exists and recreate:
        qc.delete_collection(COLLECTION)
        exists = False
    if not exists:
        qc.create_collection(
            collection_name=COLLECTION,
            vectors_config=VectorParams(size=EMBED_DIM, distance=Distance.COSINE),
        )
        for field, schema in INDEX_FIELDS.items():
            qc.create_payload_index(COLLECTION, field_name=field, field_schema=schema)
        print(f"Создана коллекция {COLLECTION} (dim={EMBED_DIM}, cosine)")


def point_id(page_id, chunk_index):
    return str(uuid.uuid5(UUID_NS, f"{page_id}:{chunk_index}"))


def index_paths(paths, recreate=False):
    oa, qc = get_clients()
    ensure_collection(qc, recreate=recreate)

    all_chunks, all_warn, pages = [], [], []
    for path in paths:
        chunks, warnings = chunk_file(path)
        all_warn.extend(warnings)
        if not chunks:
            print(f"{Path(path).name}: 0 чанков, пропуск")
            continue

        page_id = chunks[0]["page_id"]
        # снести прежние точки этой страницы (идемпотентность без полного recreate)
        if not recreate:
            qc.delete(
                collection_name=COLLECTION,
                points_selector=Filter(must=[FieldCondition(
                    key="page_id", match=MatchValue(value=page_id))]),
            )

        vectors = embed_texts(oa, [c["text"] for c in chunks])
        points = [
            PointStruct(id=point_id(page_id, c["chunk_index"]), vector=v, payload=c)
            for c, v in zip(chunks, vectors)
        ]
        qc.upsert(collection_name=COLLECTION, points=points)
        all_chunks.extend(chunks)
        pages.append((page_id, chunks[0]["page_title"], len(points)))
        print(f"{Path(path).name}: {len(points)} точек -> Qdrant")

    if all_warn:
        print("\n--- WARNINGS (подозрительные чанки) ---")
        for w in all_warn:
            print(" ", w)

    print_stats(all_chunks, len(paths))
    print(f"  проиндексировано стр.: {len(pages)}")
    print("  chunks per page:")
    for pid, title, cnt in pages:
        print(f"    {pid}  {cnt:>3} чанков  {title[:48]}")
    total = qc.count(COLLECTION, exact=True).count
    print(f"  точек в коллекции:     {total}")
    return all_chunks


def main():
    args = sys.argv[1:]
    recreate = "--recreate" in args
    pos = [a for a in args if not a.startswith("--")]

    if pos and pos[0] == "--all" or "--all" in args:
        paths = sorted((CONFLUENCE_DIR / EPIC_SLUG).glob("*.md"))
    elif pos:
        paths = [_resolve_arg(pos[0])]
    else:
        print(__doc__)
        return

    index_paths(paths, recreate=recreate)


if __name__ == "__main__":
    main()
