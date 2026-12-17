"""
smoke-гейт MCP-сервера перед LangGraph. По образцу src/smoke_test.py.

ДЫМОВОЙ сигнал «MCP-сервер и его tools не сломаны», не метрика качества. Два уровня:
  1. Функциональный — прямые вызовы _search/_status_reference/_source_page (быстро, без подпроцесса).
  2. MCP-протокольный — поднимаем сервер по stdio, list_tools + call_tool (доказывает, что это
     реально MCP-сервер, а не просто функции).

Usage:
  python src/mcp_smoke.py        # оба уровня
  python src/mcp_smoke.py --func # только функциональный
"""

import asyncio
import os
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
from chunker import EPIC_SLUG
from mcp_server import _search, _source_page, _status_reference

SERVER = Path(__file__).resolve().parent / "mcp_server.py"
TOOL_NAMES = {"search_product_knowledge", "get_status_reference", "get_source_page"}


def _check(cond, msg):
    mark = "✓" if cond else "✗"
    print(f"  {mark} {msg}")
    if not cond:
        raise AssertionError(msg)


# ----------------------------------------------------------------- функциональный

def functional_smoke():
    print("\n[1] Функциональный уровень (прямые вызовы)")

    # 1. search находит целевую страницу
    res = _search("Сколько действует QR-код при переносе eSIM?", top_k=3)
    pages = [r["page_id"] for r in res]
    _check("100001" in pages, f"search eSIM → top-3 содержит 100001 (got {pages})")

    # 2. section_filter сужает по слою
    res_ios = _search("требования к экрану", section_filter="iOS", top_k=5)
    ok = res_ios and all("ios" in (r["section_path"] or "").lower() for r in res_ios)
    _check(ok, f"section_filter='iOS' → все {len(res_ios)} результата из iOS-секций")

    # 3. domain_filter не роняет выдачу (домен один — эпик)
    res_dom = _search("коды ошибок", domain_filter=EPIC_SLUG,
                      top_k=3)
    _check(len(res_dom) > 0, f"domain_filter → непустая выдача ({len(res_dom)})")

    # 4. get_status_reference собирает непустую справку со статус-сигналами
    ref = _status_reference()
    all_lines = [s["line"] for e in ref["entries"] for s in e["signals"]]
    blob = " | ".join(all_lines)
    _check(len(ref["entries"]) > 0, f"status_reference → {len(ref['entries'])} страниц со статусами")
    _check("SetOrderState" in blob, "status_reference → есть вызов SetOrderState")
    _check(any(c in blob for c in ("ES410", "AP402", "RM409", "FG409", "DL409")),
           "status_reference → есть код ошибки (ES/AP/RM…)")
    _check("статус 23" in blob, "status_reference → присутствует статус 23")

    # 5. get_source_page склеивает страницу из чанков
    page = _source_page("100001")
    _check(page.get("n_chunks", 0) > 0, f"source_page(100001) → {page.get('n_chunks')} чанков")
    _check(bool(page.get("content")), "source_page → непустой content")
    _check(page.get("url", "").startswith("http"), "source_page → есть url-источник")

    # 6. честно-пусто на несуществующей странице
    miss = _source_page("000000000")
    _check("error" in miss, "source_page(несущ.) → честная ошибка, не падение")

    print("  → функциональный уровень OK")


# ----------------------------------------------------------------- MCP-протокол

async def protocol_smoke():
    print("\n[2] MCP-протокольный уровень (stdio: list_tools + call_tool)")
    from mcp import ClientSession, StdioServerParameters
    from mcp.client.stdio import stdio_client

    params = StdioServerParameters(command=sys.executable, args=[str(SERVER)],
                                   env=dict(os.environ))
    async with stdio_client(params) as (read, write):
        async with ClientSession(read, write) as session:
            await session.initialize()

            tools = await session.list_tools()
            names = {t.name for t in tools.tools}
            _check(TOOL_NAMES <= names, f"list_tools → {sorted(names)}")

            r = await session.call_tool("search_product_knowledge",
                                        {"query": "перенос eSIM", "top_k": 2})
            _check(not r.isError, "call_tool search_product_knowledge → без ошибки")
            data = r.structuredContent or {}
            items = data.get("result", data) if isinstance(data, dict) else data
            _check(bool(items), f"call_tool вернул структурированный результат")

            r2 = await session.call_tool("get_status_reference", {})
            _check(not r2.isError, "call_tool get_status_reference → без ошибки")

    print("  → MCP-протокольный уровень OK")


def main():
    only_func = "--func" in sys.argv[1:]
    functional_smoke()
    if not only_func:
        asyncio.run(protocol_smoke())
    print("\n" + "=" * 60)
    print("MCP smoke: ВСЕ ПРОВЕРКИ ПРОЙДЕНЫ")
    print("(дымовой сигнал)")


if __name__ == "__main__":
    main()
