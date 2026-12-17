"""
Запуск агента.

CLI:
  python -m src.agent.run "вопрос"                 # Knowledge Q&A
  python -m src.agent.run "вопрос" --image shot.png # со скриншотом (vision)
  python -m src.agent.run "оцени объём работ по семейной группе" --scope  # ветка Scope (HITL в терминале)

Программно:
  from src.agent.run import answer_question
  res = await answer_question("...")   # {answer, sources, route}
"""

import asyncio
import sys
import uuid

from langgraph.checkpoint.memory import MemorySaver
from langgraph.types import Command

from .config import ANSWER_MODEL, langsmith_on
from .graph import build_graph
from .mcp_runtime import mcp_tools


async def _drive(graph, state, config, interactive):
    """Прогнать граф, обрабатывая HITL-interrupt (scope). Возврат — финальный state."""
    result = await graph.ainvoke(state, config)
    while "__interrupt__" in result:
        payload = result["__interrupt__"][0].value
        draft = payload.get("scope_draft", "")
        if interactive:
            print("\n--- SCOPE-РАЗБОР (черновик) ---\n" + draft)
            decision = input("\n[HITL] 'approve' или правки текстом: ").strip() or "approve"
        else:
            decision = "approve"  # неинтерактивно (фронт/eval) — принимаем черновик
        result = await graph.ainvoke(Command(resume=decision), config)
    return result


async def answer_question(question, image_path=None, interactive=False, thread_id=None):
    """Главный programmatic-вход. Возвращает {answer, sources, route}."""
    config = {"configurable": {"thread_id": thread_id or str(uuid.uuid4())}}
    async with mcp_tools() as tools:
        graph = build_graph(tools, checkpointer=MemorySaver())
        state = {"question": question, "image_path": image_path}
        result = await _drive(graph, state, config, interactive)
    return {
        "answer": result.get("answer", ""),
        "sources": result.get("sources", []),
        "route": result.get("route", ""),
        "attempts": result.get("attempts", 0),
    }


def main():
    args = sys.argv[1:]
    if not args:
        print(__doc__)
        return
    image_path = None
    if "--image" in args:
        i = args.index("--image")
        image_path = args[i + 1]
        args = args[:i] + args[i + 2:]
    args = [a for a in args if a != "--scope"]  # --scope только подсказка пользователю
    question = " ".join(args)

    print(f"Модель ответа: {ANSWER_MODEL} | LangSmith: {'on' if langsmith_on() else 'off'}")
    res = asyncio.run(answer_question(question, image_path=image_path, interactive=True))
    print(f"\n=== Ветка: {res['route']} | проходов ретрива: {res['attempts']} ===")
    print("\n" + res["answer"])
    if res["sources"]:
        print("\n--- источники (метаданные) ---")
        for s in res["sources"]:
            print(f"  [{s['page_id']}] {s['page_title']} — {s['url']}")


if __name__ == "__main__":
    main()
