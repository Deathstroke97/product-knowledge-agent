"""
Retrieval для evals и A/B: dense (Qdrant) и hybrid (dense + BM25, слияние RRF).

Метрика 1 — retrieval recall@k (+ MRR) по странице-источнику.
A/B (ADR-020): dense vs hybrid на одном golden-наборе. Корпус exact-token-тяжёлый
(коды ES410, метод SetOrderState, triggerKind) — гипотеза, что BM25 поднимет находимость.

Переиспользует index.py (get_clients, COLLECTION, embed_texts) — одна точка истины.
"""

import re
import sys
from pathlib import Path

from rank_bm25 import BM25Okapi

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from index import COLLECTION, embed_texts, get_clients

_TOKEN = re.compile(r"[a-zа-яё0-9]+", re.IGNORECASE)
RRF_C = 60


def tokenize(text):
    return _TOKEN.findall((text or "").lower())


class Retriever:
    """Грузит корпус один раз; умеет dense и hybrid поиск."""

    def __init__(self):
        self.oa, self.qc = get_clients()
        records, _ = self.qc.scroll(COLLECTION, limit=10000, with_payload=True)
        self.records = records
        self.ids = [r.id for r in records]
        self.payloads = {r.id: r.payload for r in records}
        self.bm25 = BM25Okapi([tokenize(r.payload.get("text", "")) for r in records])

    def dense(self, query, k=5):
        vec = embed_texts(self.oa, [query])[0]
        res = self.qc.query_points(COLLECTION, query=vec, limit=k, with_payload=True)
        return [(p.id, p.payload) for p in res.points]

    def hybrid(self, query, k=5, prefetch=20):
        vec = embed_texts(self.oa, [query])[0]
        dres = self.qc.query_points(COLLECTION, query=vec, limit=prefetch, with_payload=True)
        dense_rank = {p.id: r for r, p in enumerate(dres.points)}

        scores = self.bm25.get_scores(tokenize(query))
        order = sorted(range(len(scores)), key=lambda i: scores[i], reverse=True)[:prefetch]
        bm25_rank = {self.ids[i]: r for r, i in enumerate(order)}

        fused = {}
        for pid, r in dense_rank.items():
            fused[pid] = fused.get(pid, 0.0) + 1.0 / (RRF_C + r)
        for pid, r in bm25_rank.items():
            fused[pid] = fused.get(pid, 0.0) + 1.0 / (RRF_C + r)
        ranked = sorted(fused, key=fused.get, reverse=True)[:k]
        return [(pid, self.payloads[pid]) for pid in ranked]

    def search(self, query, mode="dense", k=5):
        return self.hybrid(query, k) if mode == "hybrid" else self.dense(query, k)


def eval_retrieval(items, mode="dense", ks=(1, 3, 5), k_search=5):
    """Прогон по позитивным вопросам. Возврат: {recall@k..., mrr, n, per_item}."""
    r = Retriever()
    hits = {k: 0 for k in ks}
    rr_sum = 0.0
    per = []
    for it in items:
        pages = [pl.get("page_id") for _, pl in r.search(it["question"], mode=mode, k=k_search)]
        exp = it["expected_page"]
        rank = next((i + 1 for i, p in enumerate(pages) if p == exp), None)
        for k in ks:
            if rank and rank <= k:
                hits[k] += 1
        rr_sum += (1.0 / rank) if rank else 0.0
        per.append({"id": it["id"], "expected": exp, "rank": rank, "pages": pages})
    n = len(items)
    out = {f"recall@{k}": hits[k] / n for k in ks}
    out.update({"mrr": rr_sum / n, "n": n, "mode": mode, "per_item": per})
    return out


if __name__ == "__main__":
    from src.evals.golden import positives
    pos = positives()
    for mode in ("dense", "hybrid"):
        res = eval_retrieval(pos, mode=mode)
        line = "  ".join(f"{k}={v:.3f}" for k, v in res.items()
                         if k.startswith("recall") or k == "mrr")
        print(f"{mode:7} n={res['n']}  {line}")
