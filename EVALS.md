# EVALS — Product Knowledge Agent

> Автопрогон `src/evals/run_evals.py` от 2026-12-18. Golden: см. `evals/questions.md` (парсится `golden.py`).

## 1. Retrieval recall (A/B: dense vs hybrid)

Метрика 1. Попадание страницы-источника в top-k по позитивным вопросам.

| mode | n | recall@1 | recall@3 | recall@5 | MRR |
| --- | --- | --- | --- | --- | --- |
| dense | 36 | 0.972 | 1.000 | 1.000 | 0.981 |
| hybrid | 36 | 0.917 | 1.000 | 1.000 | 0.954 |

**Разница hybrid − dense:** recall@1 -0.056, recall@3 +0.000, recall@5 +0.000, mrr -0.028.

## 2. Ответ: faithfulness + relevance (LLM-as-judge)

Метрика 2. Модель-ответчик `gpt-4o`, судья — отдельная модель, ретрив `hybrid`, промпт `v3`. n=36 позитивных.

- **faithfulness (1–5):** 4.81
- **relevance (1–5):** 4.92

## 3. Honesty на scope/negative

Доля корректных отказов (не выдумал) — n=5: **80%**.

## 4. Маршрутизация

Верный класс (knowledge / scope / meta), n=52: **100%**.

## Методология

- Golden: 36 позитивных + 5 scope/negative, голосом нетехнического пользователя.
- Retrieval recall — детерминированная метрика по page_id.
- LLM-as-judge — faithfulness (нет выдумок) + relevance (по существу); судья ≠ ответчик.
- A/B retrieval: один golden-набор, два режима, одинаковый k.
