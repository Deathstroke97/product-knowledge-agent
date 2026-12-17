"""
HTTP-API над агентом для фронта на Next.js (Starlette + uvicorn — уже в зависимостях через mcp).

JSON/SSE-API с human-in-the-loop по HTTP (scope-ветка не авто-аппрувится, а отдаёт черновик и ждёт решения с фронта).

Ключевое для HITL — долгоживущее состояние:
  - ОДНА MCP-сессия и ОДИН граф с общим checkpointer на всё время жизни приложения (lifespan),
    а не по сессии на запрос. Иначе interrupt()/resume не переживают между HTTP-вызовами.
  - thread_id связывает /api/ask и /api/scope/resume в один диалог графа.

Эндпоинты:
  GET  /api/health          → {status, answer_model, retrieval_mode}
  POST /api/ask  (SSE)      → question + (опц.) image (multipart). Стримит token-события,
                              в конце done — либо scope_review (нужен HITL).
  POST /api/scope/resume    → {thread_id, decision}. decision = "approve" | текст правок.
                              Возобновляет граф; снова token/scope_review/done.

SSE-кадр: `data: {json}\n\n`, поле type ∈ {meta, token, scope_review, done, error}.

Запуск:  python -m web.app   →  http://127.0.0.1:8000
"""

import asyncio
import json
import os
import sys
import tempfile
import uuid
from contextlib import asynccontextmanager
from pathlib import Path

import uvicorn
from langgraph.checkpoint.memory import MemorySaver
from langgraph.types import Command
from starlette.applications import Starlette
from starlette.middleware import Middleware
from starlette.middleware.cors import CORSMiddleware
from starlette.responses import JSONResponse, StreamingResponse
from starlette.routing import Route

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from src.agent.config import ANSWER_MODEL
from src.agent.graph import build_graph
from src.agent.mcp_runtime import mcp_tools

# узлы, чьи LLM-токены имеет смысл стримить пользователю (router/grade — служебные, не стримим)
_STREAM_NODES = {"answer", "scope_plan"}


@asynccontextmanager
async def lifespan(app):
    """Открываем MCP-сессию и собираем граф ОДИН раз на всё приложение (см. док выше)."""
    async with mcp_tools() as tools:
        app.state.tools = tools
        app.state.checkpointer = MemorySaver()
        app.state.graph = build_graph(tools, checkpointer=app.state.checkpointer)
        app.state.lock = asyncio.Lock()  # одна stdio-MCP-сессия → прогоны графа сериализуем
        yield


def _sse(obj: dict) -> str:
    return f"data: {json.dumps(obj, ensure_ascii=False)}\n\n"


async def _stream_graph(app, graph_input, thread_id, cleanup_path=None):
    """Прогнать граф (новый запрос или resume) и отдать SSE-события.

    Стримит токены узлов из _STREAM_NODES; по завершении различает два исхода:
      - граф упёрся в interrupt() (scope HITL) → событие scope_review (ждём решения человека);
      - граф дошёл до END → событие done (route/attempts/sources/answer).
    """
    graph = app.state.graph
    config = {"configurable": {"thread_id": thread_id}}
    route = None
    interrupted = False
    draft = ""
    snapshot = None
    values = {}
    try:
        async with app.state.lock:
            async for mode, payload in graph.astream(
                graph_input, config, stream_mode=["updates", "messages"]
            ):
                if mode == "messages":
                    chunk, meta = payload
                    if meta.get("langgraph_node") in _STREAM_NODES:
                        text = chunk.content if isinstance(chunk.content, str) else ""
                        if text:
                            yield _sse({"type": "token", "text": text})
                    continue
                # mode == "updates"
                if "__interrupt__" in payload:
                    interrupted = True
                    try:
                        draft = payload["__interrupt__"][0].value.get("scope_draft", "")
                    except (AttributeError, KeyError, IndexError, TypeError):
                        draft = ""
                    continue
                for node, upd in payload.items():
                    if not isinstance(upd, dict):
                        continue
                    if node == "router" and upd.get("route"):
                        route = upd["route"]
                        yield _sse({"type": "meta", "thread_id": thread_id, "route": route})
                    # meta_answer не зовёт LLM (детерминированная карточка) — отдаём как один токен
                    if node == "meta_answer" and upd.get("answer"):
                        yield _sse({"type": "token", "text": upd["answer"]})
            snapshot = await graph.aget_state(config)
            values = snapshot.values or {}

        pending = bool(snapshot and snapshot.next and "human_review" in snapshot.next)
        if interrupted or pending:
            yield _sse({
                "type": "scope_review",
                "thread_id": thread_id,
                "draft": draft or values.get("scope_md", ""),
            })
        else:
            yield _sse({
                "type": "done",
                "route": route or values.get("route", ""),
                "attempts": values.get("attempts", 0),
                "sources": values.get("sources", []),
                "answer": values.get("answer", ""),
            })
    except Exception as exc:  # noqa: BLE001 — отдать ошибку на фронт, не рвать поток молча
        yield _sse({"type": "error", "message": str(exc)})
    finally:
        if cleanup_path and os.path.exists(cleanup_path):
            os.unlink(cleanup_path)


# ----------------------------------------------------------------- handlers

async def health(request):
    return JSONResponse({
        "status": "ok",
        "answer_model": ANSWER_MODEL,
        "retrieval_mode": os.getenv("RETRIEVAL_MODE", "hybrid"),
    })


async def ask(request):
    form = await request.form()
    question = (form.get("question") or "").strip()
    if not question:
        return JSONResponse({"error": "Пустой вопрос."}, status_code=400)

    image_path = None
    upload = form.get("image")
    if upload is not None and getattr(upload, "filename", ""):
        suffix = Path(upload.filename).suffix or ".png"
        tmp = tempfile.NamedTemporaryFile(delete=False, suffix=suffix)
        tmp.write(await upload.read())
        tmp.close()
        image_path = tmp.name

    thread_id = str(uuid.uuid4())
    state = {"question": question, "image_path": image_path}
    return StreamingResponse(
        _stream_graph(request.app, state, thread_id, cleanup_path=image_path),
        media_type="text/event-stream",
        headers={"Cache-Control": "no-cache", "X-Accel-Buffering": "no"},
    )


async def scope_resume(request):
    body = await request.json()
    thread_id = (body.get("thread_id") or "").strip()
    decision = (body.get("decision") or "approve").strip()
    if not thread_id:
        return JSONResponse({"error": "Нет thread_id."}, status_code=400)
    return StreamingResponse(
        _stream_graph(request.app, Command(resume=decision), thread_id),
        media_type="text/event-stream",
        headers={"Cache-Control": "no-cache", "X-Accel-Buffering": "no"},
    )


_origins = [o.strip() for o in os.getenv(
    "FRONTEND_ORIGINS", "http://localhost:3000").split(",") if o.strip()]

app = Starlette(
    lifespan=lifespan,
    middleware=[Middleware(CORSMiddleware, allow_origins=_origins,
                           allow_methods=["*"], allow_headers=["*"])],
    routes=[
        Route("/api/health", health, methods=["GET"]),
        Route("/api/ask", ask, methods=["POST"]),
        Route("/api/scope/resume", scope_resume, methods=["POST"]),
    ],
)


if __name__ == "__main__":
    uvicorn.run(app, host="127.0.0.1", port=8000)
