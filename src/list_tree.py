"""
DRY-RUN обхода дерева страниц эпика.

От ROOT_PAGE_ID рекурсивно обходим /child/page (с пагинацией через _links.next)
и печатаем дерево: title + page_id + есть ли дети. БЕЗ парсинга контента.

Цель: человек глазами выбирает 4-6 самых полных user story для полного парсинга.
Контент (body.storage) здесь НЕ запрашивается.
"""

import os
import sys
import time
from pathlib import Path

import requests
from dotenv import load_dotenv

PROJECT_ROOT = Path(__file__).resolve().parent.parent
load_dotenv(PROJECT_ROOT / ".env")

ROOT_PAGE_ID = os.getenv("ROOT_PAGE_ID", "")  # корневая страница эпика
REQUEST_TIMEOUT = 30
PAGE_LIMIT = 100            # сколько детей за один запрос
RATE_LIMIT_SLEEP = 0.3     # сек между запросами (Data Center троттлит)
MAX_DEPTH = 5              # страховка от слишком глубокой рекурсии

_total = 0  # счётчик найденных страниц


def get_children(base_url: str, headers: dict, page_id: str) -> list[dict]:
    """Все прямые дочерние страницы page_id, с разворачиванием пагинации."""
    children: list[dict] = []
    url = f"{base_url}/rest/api/content/{page_id}/child/page"
    params = {"limit": PAGE_LIMIT}

    while url:
        time.sleep(RATE_LIMIT_SLEEP)
        resp = requests.get(url, headers=headers, params=params, timeout=REQUEST_TIMEOUT)
        resp.raise_for_status()
        data = resp.json()
        children.extend(data.get("results", []))

        # следующая страница пагинации через _links.next (относительный путь)
        next_path = data.get("_links", {}).get("next")
        if next_path:
            url = base_url + next_path
            params = {}  # параметры уже зашиты в next
        else:
            url = None

    return children


def walk(base_url: str, headers: dict, page_id: str, depth: int) -> None:
    """Спускаемся в каждую страницу БЕЗУСЛОВНО — не доверяем флагу childTypes
    (на этой версии DC он не отдаётся). Рекурсия сама стопорится на листьях,
    когда /child/page возвращает пусто."""
    global _total
    if depth > MAX_DEPTH:
        return

    try:
        children = get_children(base_url, headers, page_id)
    except requests.exceptions.RequestException as exc:
        print(f"{'  ' * depth}⚠️  не смог получить детей {page_id}: {exc}")
        return

    for child in children:
        _total += 1
        cid = child.get("id")
        title = child.get("title", "<нет title>")
        print(f"{'  ' * depth}• [{cid}] {title}")
        walk(base_url, headers, cid, depth + 1)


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

    # Заголовок самого эпика — чтобы убедиться, что ID верный.
    try:
        root = requests.get(
            f"{base_url}/rest/api/content/{ROOT_PAGE_ID}",
            headers=headers,
            timeout=REQUEST_TIMEOUT,
        )
        root.raise_for_status()
        root_title = root.json().get("title", "<нет title>")
    except requests.exceptions.RequestException as exc:
        print(f"❌ Не смог прочитать корневую страницу {ROOT_PAGE_ID}: {exc}")
        return 1

    print(f"ROOT [{ROOT_PAGE_ID}] {root_title}\n")
    walk(base_url, headers, ROOT_PAGE_ID, depth=0)
    print(f"\nВсего страниц под эпиком: {_total}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
