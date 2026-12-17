"""
PROBE-замер «полноты» каждой story под эпиком.

Для каждой дочерней страницы тянем body.storage и СЧИТАЕМ сигналы зрелости
(статус, длина, секции, таблицы, code-блоки, картинки) — чтобы человек выбрал
4-6 самых полных. НЕ парсим в markdown, НЕ зовём LLM. Только подсчёт.

Критерий: дописанные и структурированные (есть статус, заполнены
разделы, есть таблицы); заглушки и однострочники пропускать.
"""

import os
import re
import sys
import time
from pathlib import Path

import requests
from dotenv import load_dotenv

PROJECT_ROOT = Path(__file__).resolve().parent.parent
load_dotenv(PROJECT_ROOT / ".env")

ROOT_PAGE_ID = os.getenv("ROOT_PAGE_ID", "")
REQUEST_TIMEOUT = 30
RATE_LIMIT_SLEEP = 0.3


def api_get(base_url: str, headers: dict, path: str, params: dict | None = None) -> dict:
    time.sleep(RATE_LIMIT_SLEEP)
    resp = requests.get(
        f"{base_url}{path}", headers=headers, params=params or {}, timeout=REQUEST_TIMEOUT
    )
    resp.raise_for_status()
    return resp.json()


def get_children(base_url: str, headers: dict, page_id: str) -> list[dict]:
    children, path = [], f"/rest/api/content/{page_id}/child/page"
    params = {"limit": 100}
    while path:
        data = api_get(base_url, headers, path, params)
        children.extend(data.get("results", []))
        nxt = data.get("_links", {}).get("next")
        path, params = (nxt, {}) if nxt else (None, {})
    return children


def probe(storage: str) -> dict:
    status = re.search(
        r'<ac:structured-macro ac:name="status".*?ac:name="title">(.*?)</ac:parameter>',
        storage,
        re.DOTALL,
    )
    return {
        "len": len(storage),
        "status": status.group(1).strip() if status else "—",
        "h1": len(re.findall(r"<h1", storage)),
        "panels": len(re.findall(r'ac:name="panel"', storage)),
        "tables": len(re.findall(r"<table", storage)),
        "code": len(re.findall(r'ac:name="code"', storage)),
        "expand": len(re.findall(r'ac:name="expand"', storage)),
        "img": len(re.findall(r"<ri:attachment", storage)),
    }


def main() -> int:
    base_url = os.getenv("CONFLUENCE_URL")
    pat = os.getenv("CONFLUENCE_PAT")
    if not ROOT_PAGE_ID:
        print("❌ Задайте ROOT_PAGE_ID в .env")
        return 1
    if not base_url or not pat:
        print("❌ Нет CONFLUENCE_URL / CONFLUENCE_PAT в .env")
        return 1
    base_url = base_url.rstrip("/")
    headers = {"Authorization": f"Bearer {pat}", "Accept": "application/json"}

    try:
        children = get_children(base_url, headers, ROOT_PAGE_ID)
    except requests.exceptions.RequestException as exc:
        print(f"❌ Не смог получить детей эпика: {exc}")
        return 1

    rows = []
    for ch in children:
        cid, title = ch.get("id"), ch.get("title", "")
        try:
            data = api_get(
                base_url, headers, f"/rest/api/content/{cid}", {"expand": "body.storage"}
            )
            storage = data.get("body", {}).get("storage", {}).get("value", "")
            m = probe(storage)
        except requests.exceptions.RequestException as exc:
            print(f"⚠️  {cid} {title[:40]}: {exc}")
            continue
        rows.append((cid, title, m))

    # сортировка по длине (грубый прокси полноты), вниз — заглушки
    rows.sort(key=lambda r: r[2]["len"], reverse=True)

    hdr = f'{"page_id":>10} {"chars":>7} {"h1":>3} {"pnl":>3} {"tbl":>3} {"code":>4} {"exp":>3} {"img":>3}  status / title'
    print("\n" + hdr)
    print("-" * len(hdr))
    for cid, title, m in rows:
        print(
            f'{cid:>10} {m["len"]:>7} {m["h1"]:>3} {m["panels"]:>3} {m["tables"]:>3} '
            f'{m["code"]:>4} {m["expand"]:>3} {m["img"]:>3}  '
            f'[{m["status"]}] {title[:55]}'
        )
    return 0


if __name__ == "__main__":
    sys.exit(main())
