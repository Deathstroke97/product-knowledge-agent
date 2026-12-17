"""
Golden dataset — парсится из evals/questions.md (одна точка истины).

Формат questions.md:
  '## <page_id> — <title>'   → секция позитивных вопросов с ожидаемым источником page_id
  '| Вопрос | Ожидаемый ответ |' → строки таблицы (1-я колонка = вопрос, 2-я = краткий эталон)
  '## Scope / negative ...'   → вопросы без источника (проверка границы/честности)

Возвращает список dict: {id, question, expected_page|None, expected, type}.
  type ∈ {positive, scope_negative}
"""

import re
from pathlib import Path

PROJECT_ROOT = Path(__file__).resolve().parents[2]
QUESTIONS_MD = PROJECT_ROOT / "evals" / "questions.md"

_PAGE_HDR = re.compile(r"^##\s+(\d{6,})\s+[—-]")          # '## 100001 — ...'
_NEG_HDR = re.compile(r"^##\s+Scope\s*/\s*negative", re.IGNORECASE)


def _is_table_row(line):
    s = line.strip()
    return s.startswith("|") and s.count("|") >= 2


def _cells(line):
    return [c.strip() for c in line.strip().strip("|").split("|")]


def load_golden(path=QUESTIONS_MD):
    items, idx = [], 0
    page, mode = None, None  # mode: 'positive' | 'negative' | None
    for raw in Path(path).read_text(encoding="utf-8").splitlines():
        m = _PAGE_HDR.match(raw)
        if m:
            page, mode = m.group(1), "positive"
            continue
        if _NEG_HDR.match(raw):
            page, mode = None, "negative"
            continue
        if raw.startswith("## "):  # любая иная секция выключает сбор
            mode = None
            continue
        if mode and _is_table_row(raw):
            cells = _cells(raw)
            q = cells[0]
            # пропустить шапку и разделитель таблицы
            if not q or q.lower() == "вопрос" or set(q) <= set("-: "):
                continue
            expected = cells[1] if len(cells) > 1 else ""
            idx += 1
            items.append({
                "id": f"q{idx:02d}",
                "question": q,
                "expected_page": page if mode == "positive" else None,
                "expected": expected,
                "type": "positive" if mode == "positive" else "scope_negative",
            })
    return items


def positives(items=None):
    items = items or load_golden()
    return [x for x in items if x["type"] == "positive" and x["expected_page"]]


if __name__ == "__main__":
    g = load_golden()
    pos = [x for x in g if x["type"] == "positive"]
    neg = [x for x in g if x["type"] == "scope_negative"]
    print(f"golden: {len(g)} (positive={len(pos)}, scope/negative={len(neg)})")
    for x in g[:3] + g[-2:]:
        print(f"  {x['id']} [{x['type']}] page={x['expected_page']}  {x['question'][:60]}")
