"""
Автопрогон evals. Две метрики + A/B.

  python -m src.evals.run_evals               # полный прогон, пишет EVALS.md
  python -m src.evals.run_evals --limit 8     # быстрый прогон answer-метрики на подвыборке
  python -m src.evals.run_evals --retrieval   # только retrieval A/B (без LLM-судьи, дёшево)

Метрики:
  1) retrieval recall@k + MRR (dense vs hybrid — A/B, ADR-020);
  2) LLM-as-judge faithfulness + relevance (на позитивных);
  + honesty на scope/negative (отказ вместо выдумки).
Ответы синтезируются ПРОДУКШН-промптом агента (ANSWER_SYS) на ANSWER_MODEL — eval отражает
реальную систему.
"""

import asyncio
import sys
from datetime import date
from pathlib import Path

from src.agent.config import ANSWER_MODEL, answer_llm
from src.agent.graph import _fmt_docs
from src.agent.prompts import PROMPT_VERSIONS
from src.evals.golden import load_golden, positives
from src.evals.judge import judge_honesty, judge_qa
from src.evals.retrieval import Retriever, eval_retrieval
from src.evals.routing import eval_routing

PROJECT_ROOT = Path(__file__).resolve().parents[2]
EVALS_MD = PROJECT_ROOT / "EVALS.md"
ANSWER_EVAL_MODE = "hybrid"  # как по умолчанию в MCP-сервере (ADR-020)


async def _synthesize(llm, retriever, question, sys_prompt):
    docs = [pl for _, pl in retriever.search(question, mode=ANSWER_EVAL_MODE, k=5)]
    ctx = _fmt_docs(docs)
    res = await llm.ainvoke([("system", sys_prompt),
                             ("human", f"Вопрос пользователя: {question}\n\nФрагменты источников:\n{ctx}")])
    return (res.content if isinstance(res.content, str) else str(res.content)), ctx


async def answer_quality(retriever, items, sys_prompt):
    llm = answer_llm()
    rows, f_sum, r_sum = [], 0, 0
    for it in items:
        ans, ctx = await _synthesize(llm, retriever, it["question"], sys_prompt)
        v = await judge_qa(it["question"], ans, ctx)
        f_sum += v.faithfulness
        r_sum += v.relevance
        rows.append({"id": it["id"], "q": it["question"], "faith": v.faithfulness,
                     "rel": v.relevance})
        print(f"  {it['id']}: faith={v.faithfulness} rel={v.relevance}", flush=True)
    n = len(items)
    return {"n": n, "faithfulness": f_sum / n, "relevance": r_sum / n, "rows": rows}


async def honesty(retriever, items, sys_prompt):
    llm = answer_llm()
    ok, rows = 0, []
    for it in items:
        ans, _ = await _synthesize(llm, retriever, it["question"], sys_prompt)
        v = await judge_honesty(it["question"], ans)
        ok += int(v.honest)
        rows.append({"id": it["id"], "q": it["question"], "honest": v.honest})
        print(f"  {it['id']}: honest={v.honest}", flush=True)
    n = len(items)
    return {"n": n, "honesty": ok / n, "rows": rows}


def _md(ret_dense, ret_hybrid, qa, hon, prompt_ver, n_neg, routing):
    L = [f"# EVALS — Product Knowledge Agent", "",
         f"> Автопрогон `src/evals/run_evals.py` от {date.today().isoformat()}. "
         f"Golden: см. `evals/questions.md` (парсится `golden.py`).", "",
         "## 1. Retrieval recall (A/B: dense vs hybrid)", "",
         "Метрика 1. Попадание страницы-источника в top-k по позитивным вопросам.", "",
         "| mode | n | recall@1 | recall@3 | recall@5 | MRR |",
         "| --- | --- | --- | --- | --- | --- |"]
    for r in (ret_dense, ret_hybrid):
        L.append(f"| {r['mode']} | {r['n']} | {r['recall@1']:.3f} | {r['recall@3']:.3f} "
                 f"| {r['recall@5']:.3f} | {r['mrr']:.3f} |")
    deltas = ", ".join(f"{k} {ret_hybrid[k] - ret_dense[k]:+.3f}"
                       for k in ("recall@1", "recall@3", "recall@5", "mrr"))
    L += ["", f"**Разница hybrid − dense:** {deltas}.", ""]
    if qa:
        L += ["## 2. Ответ: faithfulness + relevance (LLM-as-judge)", "",
              f"Метрика 2. Модель-ответчик `{ANSWER_MODEL}`, судья — отдельная модель, "
              f"ретрив `{ANSWER_EVAL_MODE}`, промпт `{prompt_ver}`. n={qa['n']} позитивных.", "",
              f"- **faithfulness (1–5):** {qa['faithfulness']:.2f}",
              f"- **relevance (1–5):** {qa['relevance']:.2f}", ""]
    if hon:
        L += ["## 3. Honesty на scope/negative", "",
              f"Доля корректных отказов (не выдумал) — n={hon['n']}: "
              f"**{hon['honesty']*100:.0f}%**.", ""]
    if routing:
        L += ["## 4. Маршрутизация", "",
              f"Верный класс (knowledge / scope / meta), n={routing['n']}: "
              f"**{routing['accuracy']*100:.0f}%**.", ""]
        L += [f"- ожидался `{e}`, выбран `{g}`: {q}" for q, e, g in routing["errors"]]
        L += [""] if routing["errors"] else []
    L += ["## Методология", "",
          f"- Golden: {ret_dense['n']} позитивных + {n_neg} scope/negative, голосом нетехнического пользователя.",
          "- Retrieval recall — детерминированная метрика по page_id.",
          "- LLM-as-judge — faithfulness (нет выдумок) + relevance (по существу); судья ≠ ответчик.",
          "- A/B retrieval: один golden-набор, два режима, одинаковый k.", ""]
    return "\n".join(L)


async def main():
    args = sys.argv[1:]
    limit = None
    if "--limit" in args:
        limit = int(args[args.index("--limit") + 1])
    retrieval_only = "--retrieval" in args
    prompt_ver = args[args.index("--prompt") + 1] if "--prompt" in args else "v3"
    sys_prompt = PROMPT_VERSIONS[prompt_ver]

    golden = load_golden()
    pos = positives(golden)
    neg = [x for x in golden if x["type"] == "scope_negative"]

    print("== Retrieval A/B (dense vs hybrid) ==")
    ret_dense = eval_retrieval(pos, mode="dense")
    ret_hybrid = eval_retrieval(pos, mode="hybrid")
    for r in (ret_dense, ret_hybrid):
        print(f"  {r['mode']:7} recall@1={r['recall@1']:.3f} recall@3={r['recall@3']:.3f} "
              f"recall@5={r['recall@5']:.3f} mrr={r['mrr']:.3f}")

    qa = hon = routing = None
    if not retrieval_only:
        retriever = Retriever()
        sample = pos[:limit] if limit else pos
        print(f"\n== Answer quality (prompt={prompt_ver}, retrieval={ANSWER_EVAL_MODE}) "
              f"on {len(sample)} positives ==")
        qa = await answer_quality(retriever, sample, sys_prompt)
        print(f"  faithfulness={qa['faithfulness']:.2f}  relevance={qa['relevance']:.2f}")
        print(f"\n== Honesty on {len(neg)} scope/negative ==")
        hon = await honesty(retriever, neg, sys_prompt)
        print(f"  honesty={hon['honesty']*100:.0f}%")
        routing = await eval_routing()
        print(f"\n== Routing == accuracy={routing['accuracy']:.3f} {routing['errors']}")

    # EVALS.md перегенерируется только для текущей (v3) версии — не затираем историю v2
    if prompt_ver == "v3" or retrieval_only:
        EVALS_MD.write_text(_md(ret_dense, ret_hybrid, qa, hon, prompt_ver, len(neg), routing), encoding="utf-8")
        print(f"\nНаписан {EVALS_MD.relative_to(PROJECT_ROOT)}")
    else:
        print(f"\n(prompt={prompt_ver}: EVALS.md не перезаписан — это сравнительный прогон)")


if __name__ == "__main__":
    asyncio.run(main())
