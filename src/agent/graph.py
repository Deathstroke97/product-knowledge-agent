"""
LangGraph-граф Product Knowledge Agent.

Управляющая логика (закрывает требование «ветвление + цикл + human-in-the-loop»):
  ingest → router ─┬─ knowledge: retrieve → grade ─┬─(sufficient)→ answer → END
                   │                                └─(insufficient & attempts<MAX)→ refine → retrieve   [ЦИКЛ]
                   ├─ scope: scope_retrieve → scope_plan → human_review ─┬─(approved)→ END
                   │                                       ▲              └─(revise)→ scope_plan          [ЦИКЛ + HITL]
                   │                                       └ interrupt() — подтверждение человеком
                   └─ meta: meta_answer → END   (приветствие/«кто ты»/вне скоупа — без ретрива, ADR-026)

- Ветвление: router (knowledge|scope|meta) и grade (sufficient|refine).
- Цикл: refine→retrieve (доретрив) и revise→scope_plan (доработка scope).
- HITL: human_review делает interrupt() перед финализацией scope.

Инструменты знаний берутся из НАШЕГО MCP-сервера (mcp_runtime), а не зашиты в граф.
"""

from typing import Optional, TypedDict

from langgraph.graph import END, START, StateGraph
from langgraph.types import interrupt
from pydantic import BaseModel, Field

from .config import (MAX_RETRIEVE_ATTEMPTS, RETRIEVAL_TOP_K, answer_llm,
                     router_llm)
from .mcp_runtime import call
from .prompts import ANSWER_SYS, META_ANSWER

_STATUS_HINT = ("статус", "переход", "ошибк", "код ", "code", "setorderstate")


class AgentState(TypedDict, total=False):
    question: str
    image_path: Optional[str]
    image_context: str
    query: str               # запрос для ретрива (вопрос + контекст скриншота, после refine)
    route: str               # knowledge | scope
    docs: list               # накопленные результаты search
    status_ref: Optional[dict]
    attempts: int
    sufficient: bool
    answer: str
    sources: list
    scope_md: str
    approved: Optional[bool]
    feedback: str            # правки человека для scope (HITL revise)


# ----------------------------------------------------------------- структуры LLM

class _Route(BaseModel):
    route: str = Field(description="knowledge, scope или meta")


class _Grade(BaseModel):
    sufficient: bool = Field(description="хватает ли фрагментов, чтобы ответить")
    refined_query: str = Field(default="", description="уточнённый запрос, если не хватает")


# ----------------------------------------------------------------- узлы графа

async def ingest(state: AgentState) -> dict:
    """Если есть скриншот — vision извлекает текст и подмешивает в запрос (мультимодальность)."""
    q = state["question"]
    img_ctx = ""
    if state.get("image_path"):
        from .vision import describe_screenshot
        img_ctx = describe_screenshot(state["image_path"])
        if img_ctx and img_ctx.lower() != "нет данных":
            q = f"{q}\n\n[Со скриншота экрана]: {img_ctx}"
    return {"query": q, "image_context": img_ctx, "attempts": 0, "docs": []}


async def router(state: AgentState) -> dict:
    """Ветвление: knowledge (как работает продукт) / scope (оценка объёма работ) / meta (про ассистента)."""
    llm = router_llm().with_structured_output(_Route)
    sys = ("Классифицируй запрос к ассистенту по продуктам оператора связи: SIM и eSIM, связь и "
           "интернет, роуминг, платежи, тарифы, доставка, личный кабинет.\n"
           "'knowledge' — вопрос о том, КАК работает продукт: статусы, переходы, правила, "
           "коды, поля, API, поведение экранов, условия и цены, бытовые вопросы абонента об услуге.\n"
           "'scope' — просьба ОЦЕНИТЬ ОБЪЁМ/ВЛИЯНИЕ работ по user story: какие слои затронуты, "
           "breakdown задач, риски, что нужно сделать для реализации.\n"
           "'meta' — ТОЛЬКО приветствие, благодарность, болтовня или вопрос про самого "
           "ассистента (кто ты, что умеешь).\n"
           "Вопрос может не называть услугу прямо: «Кто может это отменить?», «А если опоздать?». "
           "Это knowledge: поиск сам покажет, есть ли ответ. Всё, что не scope и не явный meta, "
           "относи к knowledge.\n"
           "Ответь route=knowledge, route=scope или route=meta.")
    res = await llm.ainvoke([("system", sys), ("human", state["query"])])
    route = res.route if res.route in ("scope", "meta") else "knowledge"
    return {"route": route}


def _fmt_docs(docs):
    out = []
    for i, d in enumerate(docs, 1):
        out.append(f"[{i}] {d.get('page_title')} — {d.get('section_path')}\n"
                   f"источник: {d.get('url')}\n{d.get('body')}")
    return "\n\n---\n\n".join(out)


def _sources(docs):
    seen, out = set(), []
    for d in docs:
        key = (d.get("page_id"), d.get("url"))
        if key in seen:
            continue
        seen.add(key)
        out.append({"page_title": d.get("page_title"), "url": d.get("url"),
                    "page_id": d.get("page_id")})
    return out


# --- knowledge branch ---

async def retrieve(state: AgentState, tools) -> dict:
    """Поиск по MCP search_product_knowledge (+ get_status_reference для статус-вопросов)."""
    query = state["query"]
    new = await call(tools, "search_product_knowledge",
                     {"query": query, "top_k": RETRIEVAL_TOP_K})
    docs = list(state.get("docs") or [])
    docs.extend(new if isinstance(new, list) else [new])

    upd = {"docs": docs, "attempts": state.get("attempts", 0) + 1}
    if state.get("status_ref") is None and any(h in query.lower() for h in _STATUS_HINT):
        upd["status_ref"] = await call(tools, "get_status_reference", {})
    return upd


async def grade(state: AgentState) -> dict:
    """Ветвление + основа цикла: достаточно ли контекста, иначе уточнить запрос."""
    if state.get("attempts", 0) >= MAX_RETRIEVE_ATTEMPTS:
        return {"sufficient": True}  # лимит цикла — идём отвечать с тем, что есть
    llm = router_llm().with_structured_output(_Grade)
    sys = ("Ты оцениваешь, ХВАТАЕТ ли найденных фрагментов, чтобы ответить на вопрос "
           "по существу. Если да — sufficient=true. Если нет — sufficient=false и дай "
           "refined_query: более конкретную переформулировку (синонимы, термины, коды).")
    res = await llm.ainvoke([("system", sys),
                             ("human", f"Вопрос: {state['query']}\n\nФрагменты:\n{_fmt_docs(state['docs'])[:6000]}")])
    if res.sufficient or not res.refined_query.strip():
        return {"sufficient": True}
    return {"sufficient": False, "query": res.refined_query.strip()}


async def refine(state: AgentState) -> dict:
    """Узел цикла: запрос уже переформулирован в grade — просто метим проход."""
    return {}


async def answer(state: AgentState) -> dict:
    llm = answer_llm()
    ctx = _fmt_docs(state["docs"])
    if state.get("status_ref") and state["status_ref"].get("entries"):
        ctx += "\n\n=== Справка по статусам (get_status_reference) ===\n"
        for e in state["status_ref"]["entries"]:
            lines = "; ".join(s["line"] for s in e["signals"][:8])
            ctx += f"\n{e['page_title']}: {lines}"
    res = await llm.ainvoke([("system", ANSWER_SYS),
                             ("human", f"Вопрос пользователя: {state['question']}\n\n"
                                       f"Фрагменты источников:\n{ctx}")])
    text = res.content if isinstance(res.content, str) else str(res.content)
    return {"answer": text, "sources": _sources(state["docs"])}


# --- meta branch (приветствие / «кто ты» / вне скоупа) ---

async def meta_answer(state: AgentState) -> dict:
    """Детерминированный ответ-«карточка» без ретрива и без LLM (ADR-026): кто ассистент,
    что умеет, граница скоупа. Так мета-запрос не уходит в RAG и не выдумывает себе назначение."""
    return {"answer": META_ANSWER, "sources": []}


# --- scope branch (минимальная + HITL) ---

async def scope_retrieve(state: AgentState, tools) -> dict:
    new = await call(tools, "search_product_knowledge",
                     {"query": state["query"], "top_k": RETRIEVAL_TOP_K})
    return {"docs": new if isinstance(new, list) else [new]}


SCOPE_SYS = (
    "Ты — продуктовый аналитик. На основе фрагментов user story составь КОРОТКИЙ scope-разбор "
    "для оценки объёма работ:\n"
    "- Затронутые слои (iOS/Android, WEB, Backend, API) — по тому, что есть в источниках;\n"
    "- Breakdown ключевых задач (маркированно, 3–7 пунктов);\n"
    "- Риски и открытые вопросы.\n"
    "Опирайся только на источники, не выдумывай. Если человек прислал правки — учти их. На русском."
)


async def scope_plan(state: AgentState) -> dict:
    llm = answer_llm()
    human = f"User story (фрагменты):\n{_fmt_docs(state['docs'])[:6000]}\n\nЗапрос: {state['question']}"
    if state.get("feedback"):
        human += f"\n\nПравки ревьюера (учти их): {state['feedback']}"
    res = await llm.ainvoke([("system", SCOPE_SYS), ("human", human)])
    text = res.content if isinstance(res.content, str) else str(res.content)
    return {"scope_md": text}


async def human_review(state: AgentState) -> dict:
    """HUMAN-IN-THE-LOOP: прерываемся и ждём решения человека (approve / revise)."""
    decision = interrupt({
        "scope_draft": state["scope_md"],
        "prompt": "Подтвердите scope-разбор: ответьте 'approve' или дайте правки текстом.",
    })
    # decision приходит при возобновлении (Command(resume=...))
    if isinstance(decision, dict):
        text = (decision.get("decision") or decision.get("feedback") or "").strip()
    else:
        text = str(decision or "").strip()
    if text.lower() in ("approve", "ok", "да", "approved", "yes", ""):
        return {"approved": True, "answer": state["scope_md"],
                "sources": _sources(state["docs"])}
    return {"approved": False, "feedback": text}


# ----------------------------------------------------------------- сборка графа

def _route_branch(state: AgentState):
    return state["route"]


def _grade_branch(state: AgentState):
    return "answer" if state.get("sufficient") else "refine"


def _review_branch(state: AgentState):
    return END if state.get("approved") else "scope_plan"


def build_graph(tools, checkpointer=None):
    """Собрать и скомпилировать граф. tools — словарь MCP-инструментов (mcp_runtime)."""
    g = StateGraph(AgentState)

    async def retrieve_node(s):        # async-обёртки, иначе LangGraph не await'ит корутину
        return await retrieve(s, tools)

    async def scope_retrieve_node(s):
        return await scope_retrieve(s, tools)

    g.add_node("ingest", ingest)
    g.add_node("router", router)
    g.add_node("retrieve", retrieve_node)
    g.add_node("grade", grade)
    g.add_node("refine", refine)
    g.add_node("answer", answer)
    g.add_node("meta_answer", meta_answer)
    g.add_node("scope_retrieve", scope_retrieve_node)
    g.add_node("scope_plan", scope_plan)
    g.add_node("human_review", human_review)

    g.add_edge(START, "ingest")
    g.add_edge("ingest", "router")
    g.add_conditional_edges("router", _route_branch,
                            {"knowledge": "retrieve", "scope": "scope_retrieve",
                             "meta": "meta_answer"})
    g.add_edge("retrieve", "grade")
    g.add_conditional_edges("grade", _grade_branch,
                            {"answer": "answer", "refine": "refine"})
    g.add_edge("refine", "retrieve")
    g.add_edge("answer", END)
    g.add_edge("meta_answer", END)
    g.add_edge("scope_retrieve", "scope_plan")
    g.add_edge("scope_plan", "human_review")
    g.add_conditional_edges("human_review", _review_branch,
                            {END: END, "scope_plan": "scope_plan"})

    return g.compile(checkpointer=checkpointer)
