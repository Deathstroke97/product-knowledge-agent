"""
собственный MCP-сервер «Product Knowledge» поверх индекса Qdrant.

Три ПРИКЛАДНЫХ tool, делятся по ТИПУ операции, НЕ хардкод под вопрос:
  1. search_product_knowledge(query, section_filter?, domain_filter?, top_k) —
     семантический поиск С ФИЛЬТРОМ по метаданным (слой/домен).
  2. get_status_reference(domain?) — структурированная справка по статусам/кодам/переходам,
     СОБИРАЕТСЯ ИЗ ИНДЕКСА на лету (единой таблицы статусов в корпусе нет — ADR-017),
     не хардкодит и не выдумывает.
  3. get_source_page(page_id) — полный источник страницы, реконструируется из её чанков
     (сервер самодостаточен: вектор-стор и есть «сервер знаний» — ADR-018).

Зачем MCP, а не функции: tools переиспользуемы вне графа — тот же сервер цепляется к
Claude Desktop / другому агенту / LangGraph-адаптеру. Обоснование — переиспользуемость.

Транспорт: stdio (локальный стандарт). Логика каждого tool — в приватной функции
(_search/_status_reference/_source_page), @mcp.tool() — тонкая обёртка → тестируется и
напрямую (src/mcp_smoke.py, функц. уровень), и через MCP-протокол.

Retrieval: _retrieve(..., mode="hybrid" | "dense"), режим задаёт RETRIEVAL_MODE (ADR-020).

Usage:
  python src/mcp_server.py            # запустить MCP-сервер (stdio)
  python src/mcp_smoke.py             # smoke-гейт (функц. + MCP-протокол)
"""

import os
import re
import sys
from pathlib import Path

from mcp.server.fastmcp import FastMCP
from qdrant_client.models import FieldCondition, Filter, MatchValue
from rank_bm25 import BM25Okapi

sys.path.insert(0, str(Path(__file__).resolve().parent))
from index import COLLECTION, embed_texts, get_clients

mcp = FastMCP("product-knowledge")

# Словарь ДОМЕНА статусов (НЕ вопросы пользователя) — чем «прощупываем» индекс в
# get_status_reference. Это операция «дай справку по статусам», корпус-независима.
STATUS_QUERIES = [
    "статус заказа и его переходы",
    "обновление статуса заказа SetOrderState",
    "коды ошибок и статусы ответа сервера",
    "переходы между экранами и состояниями",
]

# Статус-сигналы в тексте чанка (ADR-017): коды ответа/ошибки, номер статуса, вызовы
# SetOrderState, явные строки переходов. На демо-корпусе ловит ES410/AP402, «статус 23».
_CODE_RE = re.compile(r"\b[A-Z]{2,3}\d{3}\b")
_STATUS_NUM_RE = re.compile(r"статус[а-яё]*\s+№?\s*\d+", re.IGNORECASE)
_UPDATE_RE = re.compile(r"SetOrderState\w*", re.IGNORECASE)
_ARROWS = ("→", "->")

_clients_cache = None


def _clients():
    """Ленивая инициализация (OpenAI, Qdrant) один раз на процесс сервера."""
    global _clients_cache
    if _clients_cache is None:
        _clients_cache = get_clients()
    return _clients_cache


def _build_filter(domain=None):
    """domain → нативный Qdrant-фильтр (exact keyword, индекс есть). section НЕ сюда —
    он пост-фильтр подстрокой по section_path (ADR-016)."""
    must = []
    if domain:
        must.append(FieldCondition(key="domain", match=MatchValue(value=domain)))
    return Filter(must=must) if must else None


# --- retrieval: hybrid (dense + BM25, слияние RRF) по умолчанию — победитель A/B (ADR-020) ---
RETRIEVAL_MODE = os.getenv("RETRIEVAL_MODE", "hybrid")  # hybrid | dense
RRF_C = 60
_TOKEN = re.compile(r"[a-zа-яё0-9]+", re.IGNORECASE)
_hybrid_cache = None


class _Hit:
    """Лёгкая точка результата (унифицирует dense и hybrid): .id / .payload / .score."""
    __slots__ = ("id", "payload", "score")

    def __init__(self, id_, payload, score):
        self.id, self.payload, self.score = id_, payload, score


def _tokenize(text):
    return _TOKEN.findall((text or "").lower())


def _hybrid_index(qc):
    """Ленивый BM25-индекс по всему корпусу (scroll один раз на процесс)."""
    global _hybrid_cache
    if _hybrid_cache is None:
        records, _ = qc.scroll(collection_name=COLLECTION, limit=10000, with_payload=True)
        ids = [r.id for r in records]
        payloads = {r.id: r.payload for r in records}
        bm25 = BM25Okapi([_tokenize(r.payload.get("text", "")) for r in records])
        _hybrid_cache = (ids, payloads, bm25)
    return _hybrid_cache


def _retrieve(oa, qc, query, domain=None, limit=5, mode=None):
    """Retrieval-вызов. mode='hybrid' (по умолчанию) или 'dense' (шов ADR-016/020)."""
    mode = mode or RETRIEVAL_MODE
    vec = embed_texts(oa, [query])[0]
    if mode != "hybrid":
        res = qc.query_points(collection_name=COLLECTION, query=vec,
                              query_filter=_build_filter(domain), limit=limit, with_payload=True)
        return [_Hit(p.id, p.payload, p.score) for p in res.points]

    # hybrid: dense-prefetch + BM25-prefetch, слияние Reciprocal Rank Fusion
    prefetch = max(limit * 4, 20)
    dres = qc.query_points(collection_name=COLLECTION, query=vec,
                           query_filter=_build_filter(domain), limit=prefetch, with_payload=True)
    dense_rank = {p.id: r for r, p in enumerate(dres.points)}
    payloads = {p.id: p.payload for p in dres.points}

    ids, all_payloads, bm25 = _hybrid_index(qc)
    scores = bm25.get_scores(_tokenize(query))
    bm25_rank, taken = {}, 0
    for i in sorted(range(len(scores)), key=lambda i: scores[i], reverse=True):
        pid = ids[i]
        if domain and all_payloads[pid].get("domain") != domain:
            continue
        bm25_rank[pid] = taken
        payloads.setdefault(pid, all_payloads[pid])
        taken += 1
        if taken >= prefetch:
            break

    fused = {}
    for pid, r in dense_rank.items():
        fused[pid] = fused.get(pid, 0.0) + 1.0 / (RRF_C + r)
    for pid, r in bm25_rank.items():
        fused[pid] = fused.get(pid, 0.0) + 1.0 / (RRF_C + r)
    ranked = sorted(fused, key=fused.get, reverse=True)[:limit]
    return [_Hit(pid, payloads[pid], round(fused[pid], 4)) for pid in ranked]


def _fmt(point):
    """Точка Qdrant → плоский dict для ответа tool (чистый body — то, что цитируется)."""
    pl = point.payload or {}
    return {
        "score": round(float(point.score), 4),
        "page_id": pl.get("page_id"),
        "page_title": pl.get("page_title"),
        "section": pl.get("section"),
        "section_path": pl.get("section_path"),
        "url": pl.get("url"),
        "has_table": pl.get("has_table", False),
        "has_vision": pl.get("has_vision", False),
        "part": pl.get("part", 1),
        "n_parts": pl.get("n_parts", 1),
        "body": pl.get("body", ""),
    }


# ----------------------------------------------------------------- tool 1: search

def _search(query, section_filter=None, domain_filter=None, top_k=5):
    oa, qc = _clients()
    # section_filter — пост-фильтр подстрокой по section_path → over-fetch, потом срез
    fetch = max(top_k * 8, 40) if section_filter else top_k
    points = _retrieve(oa, qc, query, domain=domain_filter, limit=fetch)
    if section_filter:
        sf = section_filter.lower()
        points = [p for p in points
                  if sf in (p.payload or {}).get("section_path", "").lower()]
    return [_fmt(p) for p in points[:top_k]]


# --------------------------------------------------------- tool 2: status reference

def _status_signals(body):
    """Строки тела чанка, несущие статус-сигнал (код / номер статуса / SetOrderState /
    явный переход). Возвращает уникальные строки в порядке появления."""
    out, seen = [], set()
    for raw in body.split("\n"):
        line = raw.strip(" \t|-*").strip()
        if not line:
            continue
        is_signal = (
            _CODE_RE.search(line)
            or _STATUS_NUM_RE.search(line)
            or _UPDATE_RE.search(line)
            or line.lower().startswith("переход")
            or (any(a in line for a in _ARROWS)
                and ("статус" in line.lower() or "status" in line.lower()))
        )
        if is_signal and line not in seen:
            seen.add(line)
            out.append(line)
    return out


def _status_reference(domain=None):
    oa, qc = _clients()
    # собрать уникальные чанки по статус-словарю (дедуп по point-id)
    chunks = {}
    for q in STATUS_QUERIES:
        for p in _retrieve(oa, qc, q, domain=domain, limit=8):
            chunks.setdefault(p.id, p)

    # сгруппировать сигналы по странице
    pages = {}
    for p in chunks.values():
        pl = p.payload or {}
        signals = _status_signals(pl.get("body", ""))
        if not signals:
            continue
        pid = pl.get("page_id")
        entry = pages.setdefault(pid, {
            "page_id": pid,
            "page_title": pl.get("page_title"),
            "url": pl.get("url"),
            "signals": [],
            "_seen": set(),
        })
        for s in signals:
            if s in entry["_seen"]:
                continue
            entry["_seen"].add(s)
            entry["signals"].append({"section": pl.get("section_path"), "line": s})

    entries = []
    for e in pages.values():
        e.pop("_seen", None)
        entries.append(e)
    entries.sort(key=lambda e: len(e["signals"]), reverse=True)

    note = ("Справка собрана из индекса по статус-сигналам (коды, номера статусов, "
            "SetOrderState, переходы); единой таблицы статусов в источниках нет.")
    if not entries:
        note = ("В индексе не найдено статус-сигналов"
                + (f" для домена '{domain}'." if domain else "."))
    return {"domain": domain or "all", "entries": entries, "note": note}


# ------------------------------------------------------------- tool 3: source page

def _source_page(page_id):
    _, qc = _clients()
    records, _ = qc.scroll(
        collection_name=COLLECTION,
        scroll_filter=Filter(must=[FieldCondition(
            key="page_id", match=MatchValue(value=page_id))]),
        limit=512, with_payload=True,
    )
    if not records:
        return {"page_id": page_id, "error": "Страница не найдена в индексе."}

    records.sort(key=lambda r: (r.payload or {}).get("chunk_index", 0))
    head = records[0].payload or {}
    blocks = [(r.payload or {}).get("body", "") for r in records]
    content = "\n\n".join(b for b in blocks if b)
    return {
        "page_id": page_id,
        "page_title": head.get("page_title"),
        "url": head.get("url"),
        "n_chunks": len(records),
        "content": content,
    }


# ----------------------------------------------------------------- MCP tool обёртки

@mcp.tool()
def search_product_knowledge(query: str, section_filter: str | None = None,
                             domain_filter: str | None = None, top_k: int = 5) -> list[dict]:
    """Семантический поиск по продуктовой документации с фильтром по метаданным.

    Используй для вопросов «как работает продукт». section_filter сужает по слою/секции
    (подстрока section_path: 'iOS', 'Backend', 'CMS', 'ошиб'); domain_filter — по
    домену/эпику (точное совпадение). Возвращает top_k чанков с текстом и ссылкой-источником.
    """
    return _search(query, section_filter, domain_filter, top_k)


@mcp.tool()
def get_status_reference(domain: str | None = None) -> dict:
    """Структурированная справка по статусам заказа, кодам ответа/ошибок и переходам.

    Собирается из индекса на лету (коды вида ES410/AP402, номера статусов, вызовы
    SetOrderState, переходы). Для вопросов саппорта/PO «какой статус после X», «что значит код Y».
    domain опционально сужает по домену. Если статус-сигналов нет — вернёт пустой список (не выдумывает).
    """
    return _status_reference(domain)


@mcp.tool()
def get_source_page(page_id: str) -> dict:
    """Полный источник страницы по page_id (склеен из её чанков по порядку).

    Используй, когда одного найденного чанка мало и нужен более широкий контекст страницы.
    Возвращает page_title, url и полный текст content.
    """
    return _source_page(page_id)


if __name__ == "__main__":
    mcp.run(transport="stdio")
