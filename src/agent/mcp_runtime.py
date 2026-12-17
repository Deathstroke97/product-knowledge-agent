"""
Рантайм MCP-клиента для графа: ОДНА долгоживущая stdio-сессия к нашему MCP-серверу
(а не подпроцесс на каждый вызов tool). Граф зовёт инструменты через реальный MCP-протокол
(langchain-mcp-adapters) — это и есть «граф потребляет наш MCP-сервер».

Использование:
    async with mcp_tools() as tools:
        res = await call(tools, "search_product_knowledge", {"query": "...", "top_k": 5})
"""

import json
import sys
from contextlib import asynccontextmanager
from pathlib import Path

from langchain_mcp_adapters.client import MultiServerMCPClient
from langchain_mcp_adapters.tools import load_mcp_tools

SERVER = str(Path(__file__).resolve().parents[1] / "mcp_server.py")


@asynccontextmanager
async def mcp_tools():
    """Открывает одну сессию к MCP-серверу и отдаёт {tool_name: BaseTool}."""
    client = MultiServerMCPClient({
        "product-knowledge": {
            "command": sys.executable,
            "args": [SERVER],
            "transport": "stdio",
        }
    })
    async with client.session("product-knowledge") as session:
        tools = await load_mcp_tools(session)
        yield {t.name: t for t in tools}


def _loads(s):
    try:
        return json.loads(s)
    except (json.JSONDecodeError, TypeError):
        return s


def _parse(result):
    """Результат MCP-tool (str | list[content-block] | dict) → нативный Python."""
    if isinstance(result, str):
        return _loads(result)
    if isinstance(result, dict):
        return _loads(result.get("text", "")) if result.get("type") == "text" else result
    if isinstance(result, list):
        out = []
        for b in result:
            if isinstance(b, dict) and b.get("type") == "text":
                out.append(_loads(b["text"]))
            else:
                out.append(b)
        return out[0] if len(out) == 1 else out
    return result


async def call(tools, name, args):
    """Вызвать MCP-tool по имени и вернуть распарсенный результат."""
    raw = await tools[name].ainvoke(args)
    return _parse(raw)
