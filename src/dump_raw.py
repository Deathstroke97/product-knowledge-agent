"""
выгрузка ПОЛНОГО сырого body.storage одной страницы в файл
для совместного изучения формата. Это НЕ парсер: только сохраняем raw + считаем,
какие макросы встречаются (разведка перед написанием парсера).

Одна страница, один запрос. Без обхода дерева, без парсинга в markdown.
"""

import os
import re
import sys
from collections import Counter
from pathlib import Path

import requests
from dotenv import load_dotenv

PROJECT_ROOT = Path(__file__).resolve().parent.parent
load_dotenv(PROJECT_ROOT / ".env")

PAGE_ID = os.getenv("PAGE_ID", "")
REQUEST_TIMEOUT = 30
OUT_DIR = PROJECT_ROOT / "data" / "_raw"


def fetch_storage(base_url: str, pat: str) -> tuple[str, str]:
    endpoint = f"{base_url.rstrip('/')}/rest/api/content/{PAGE_ID}"
    headers = {"Authorization": f"Bearer {pat}", "Accept": "application/json"}
    resp = requests.get(
        endpoint,
        headers=headers,
        params={"expand": "body.storage"},
        timeout=REQUEST_TIMEOUT,
    )
    resp.raise_for_status()
    data = resp.json()
    title = data.get("title", "<нет title>")
    storage = data.get("body", {}).get("storage", {}).get("value", "")
    return title, storage


def inventory(storage: str) -> None:
    """Лёгкая разведка: что и сколько раз встречается. Без парсинга — просто счёт."""
    macros = Counter(re.findall(r'<ac:structured-macro[^>]*\bac:name="([^"]+)"', storage))
    panel_titles = re.findall(
        r'<ac:parameter ac:name="title">(.*?)</ac:parameter>', storage, re.DOTALL
    )
    counts = {
        "structured-macro (всего)": len(re.findall(r"<ac:structured-macro", storage)),
        "<table>": len(re.findall(r"<table", storage)),
        "<ac:layout-section>": len(re.findall(r"<ac:layout-section", storage)),
        "<ac:layout-cell>": len(re.findall(r"<ac:layout-cell", storage)),
        "<ac:image>": len(re.findall(r"<ac:image", storage)),
        "<ri:attachment>": len(re.findall(r"<ri:attachment", storage)),
        "<ri:url> (внешние)": len(re.findall(r"<ri:url", storage)),
        "<ac:link>": len(re.findall(r"<ac:link", storage)),
        "<h1>-<h4>": len(re.findall(r"<h[1-4]", storage)),
    }

    print("\n=== Инвентаризация макросов / элементов ===")
    for k, v in counts.items():
        print(f"  {k:28} {v}")

    print("\n  Макросы по ac:name (имя → кол-во):")
    for name, n in macros.most_common():
        print(f"    {name:24} {n}")

    if panel_titles:
        print("\n  title-параметры (вероятные границы секций для chunking):")
        for t in panel_titles:
            print(f"    • {t.strip()}")


def main() -> int:
    base_url = os.getenv("CONFLUENCE_URL")
    pat = os.getenv("CONFLUENCE_PAT")
    if not PAGE_ID:
        print("❌ Задайте PAGE_ID в .env")
        return 1
    if not base_url or not pat:
        print("❌ Нет CONFLUENCE_URL / CONFLUENCE_PAT в .env")
        return 1

    try:
        title, storage = fetch_storage(base_url, pat)
    except requests.exceptions.RequestException as exc:
        print(f"❌ Ошибка запроса: {exc}")
        return 1

    if not storage:
        print("❌ body.storage пуст.")
        return 1

    OUT_DIR.mkdir(parents=True, exist_ok=True)
    out_path = OUT_DIR / f"{PAGE_ID}.xml"
    out_path.write_text(storage, encoding="utf-8")

    print(f"title: {title}")
    print(f"✅ Сырой body.storage сохранён: {out_path.relative_to(PROJECT_ROOT)}")
    print(f"   длина: {len(storage)} символов")

    inventory(storage)
    return 0


if __name__ == "__main__":
    sys.exit(main())
