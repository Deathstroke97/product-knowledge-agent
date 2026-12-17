"""
retrieval smoke test поверх Qdrant.

Для каждого вопроса (из evals/questions.md): эмбеддим, ищем top-5, печатаем top-3
(score / page_title / section / preview) и помечаем, попал ли ожидаемый page_id
в top-3 / top-5. В конце — Recall@3 / Recall@5.

ВАЖНО: это ДЫМОВОЙ сигнал «ретрив не сломан», а не метрика качества. Полный
eval-пайплайн (golden >=30, автопрогон, LLM-as-judge на faithfulness/relevance) —
в src/evals/.

Usage:
  python src/smoke_test.py            # все вопросы
  python src/smoke_test.py 100001  # только вопросы с expected_page=100001
  python src/smoke_test.py "свой вопрос"   # ad-hoc запрос (top-5, без pass/fail)
"""

import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
from index import COLLECTION, embed_texts, get_clients

# Вопросы голосом нетехнического пользователя + ожидаемый источник (page_id).
# section_hint — мягкая подсказка (подстрока в section_path) для глазной проверки,
# НЕ pass/fail. Жёсткий gate — только expected_page.
SMOKE_QUERIES = [
    {"q": "Сколько действует QR-код при переносе eSIM?", "page": "100001", "section_hint": "iOS"},
    {"q": "Что означает ошибка ES410?", "page": "100001", "section_hint": "ошибок"},
    {"q": "Сколько раз в сутки срабатывает автоплатёж по порогу?",
     "page": "100002", "section_hint": "Ограничения"},
    {"q": "Когда система повторит списание, если банк отказал?",
     "page": "100002", "section_hint": "попытки"},
    {"q": "Когда начинается срок роумингового пакета?", "page": "100003", "section_hint": "Активация"},
    {"q": "Сколько человек может быть в семейной группе?", "page": "100004", "section_hint": "Состав"},
    {"q": "Сколько раз можно перенести доставку SIM?", "page": "100005", "section_hint": "Перенос"},
]

TOP_K = 5
SHOW = 3


def search(oa, qc, query, limit=TOP_K):
    vec = embed_texts(oa, [query])[0]
    res = qc.query_points(collection_name=COLLECTION, query=vec,
                          limit=limit, with_payload=True)
    return res.points


def preview(payload, n=150):
    body = payload.get("body", "")
    return " ".join(body.split())[:n]


def run_query(oa, qc, item):
    points = search(oa, qc, item["q"])
    expect = item.get("page")
    hint = item.get("section_hint", "")

    top_pages = [p.payload.get("page_id") for p in points]
    in3 = expect in top_pages[:3] if expect else None
    in5 = expect in top_pages[:5] if expect else None

    print(f"\nВопрос: {item['q']}")
    if expect:
        tag3 = "✓" if in3 else "✗"
        tag5 = "✓" if in5 else "✗"
        print(f"  ожидаем page_id={expect}   top-3: {tag3}   top-5: {tag5}")
    for rank, p in enumerate(points[:SHOW], start=1):
        pl = p.payload
        mark = ""
        if expect and pl.get("page_id") == expect:
            mark = " <-- target page"
            if hint and hint.lower() in pl.get("section_path", "").lower():
                mark += " (section✓)"
        print(f"  {rank}. score={p.score:.3f}  [{pl.get('page_id')}] "
              f"{pl.get('page_title', '')[:40]}{mark}")
        part = "" if pl.get("n_parts", 1) == 1 else f" (часть {pl.get('part')}/{pl.get('n_parts')})"
        print(f"     section: {pl.get('section_path', '')}{part}")
        print(f"     preview: {preview(pl)}")
    return in3, in5


def main():
    args = sys.argv[1:]
    oa, qc = get_clients()

    # ad-hoc свободный запрос
    if args and not args[0].isdigit():
        points = search(oa, qc, args[0])
        print(f"\nЗапрос: {args[0]}")
        for rank, p in enumerate(points[:SHOW], start=1):
            pl = p.payload
            print(f"  {rank}. score={p.score:.3f}  [{pl.get('page_id')}] "
                  f"{pl.get('page_title', '')[:40]}")
            part = "" if pl.get("n_parts", 1) == 1 else f" (часть {pl.get('part')}/{pl.get('n_parts')})"
            print(f"     section: {pl.get('section_path', '')}{part}")
            print(f"     preview: {preview(pl)}")
        return

    queries = SMOKE_QUERIES
    if args and args[0].isdigit():
        queries = [q for q in SMOKE_QUERIES if q.get("page") == args[0]]
        print(f"Фильтр по expected_page={args[0]}: {len(queries)} вопрос(ов)")

    hits3 = hits5 = 0
    scored = [q for q in queries if q.get("page")]
    for item in queries:
        in3, in5 = run_query(oa, qc, item)
        if item.get("page"):
            hits3 += int(bool(in3))
            hits5 += int(bool(in5))

    if scored:
        n = len(scored)
        print("\n" + "=" * 60)
        print(f"Recall@3: {hits3}/{n} = {hits3 / n:.2f}   "
              f"Recall@5: {hits5}/{n} = {hits5 / n:.2f}")
        print("(дымовой сигнал ретрива)")


if __name__ == "__main__":
    main()
