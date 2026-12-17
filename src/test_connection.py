"""
проверка доступа к Confluence API на ОДНОЙ странице.

Цель: убедиться, что
  - Personal Access Token авторизуется (Bearer header, НЕ basic auth);
  - API отдаёт контент;
  - видно, в каком виде приходит storage-формат (XHTML с макросами Confluence).

Один запрос, одна страница, без рекурсии, без парсинга, без обхода дерева.
"""

import os
import sys
from pathlib import Path

import requests
from dotenv import load_dotenv

# Грузим .env именно из корня проекта (.env), а не из родительских
# директорий.
PROJECT_ROOT = Path(__file__).resolve().parent.parent
load_dotenv(PROJECT_ROOT / ".env")

PAGE_ID = os.getenv("PAGE_ID", "")
REQUEST_TIMEOUT = 30  # сек


def main() -> int:
    base_url = os.getenv("CONFLUENCE_URL")
    pat = os.getenv("CONFLUENCE_PAT")

    if not PAGE_ID:
        print("❌ Задайте PAGE_ID в .env")
        return 1
    if not base_url or not pat:
        print("❌ Не заданы переменные окружения.")
        print("   Скопируй .env.example в .env и впиши CONFLUENCE_URL и CONFLUENCE_PAT.")
        return 1

    base_url = base_url.rstrip("/")
    endpoint = f"{base_url}/rest/api/content/{PAGE_ID}"
    params = {"expand": "body.storage"}

    # PAT через Bearer — НЕ basic auth, НЕ логин/пароль.
    headers = {
        "Authorization": f"Bearer {pat}",
        "Accept": "application/json",
    }

    print(f"→ GET {endpoint}?expand=body.storage")
    print("  auth: Bearer <PAT>\n")

    try:
        resp = requests.get(
            endpoint, headers=headers, params=params, timeout=REQUEST_TIMEOUT
        )
    except requests.exceptions.ConnectionError:
        print(f"❌ Не удалось подключиться к {base_url}.")
        print("   Проверь URL, сеть/VPN, доступность Confluence.")
        return 1
    except requests.exceptions.Timeout:
        print(f"❌ Таймаут запроса ({REQUEST_TIMEOUT}s). Сервер не ответил вовремя.")
        return 1
    except requests.exceptions.RequestException as exc:
        print(f"❌ Ошибка запроса: {exc}")
        return 1

    print(f"HTTP status: {resp.status_code} {resp.reason}")

    # Понятные сообщения по типовым кодам.
    if resp.status_code == 401:
        print("❌ 401 Unauthorized — токен не принят.")
        print("   PAT недействителен/истёк, или передан не как Bearer. Перевыпусти токен.")
        return 1
    if resp.status_code == 403:
        print("❌ 403 Forbidden — токен валиден, но нет прав на эту страницу/спейс.")
        return 1
    if resp.status_code == 404:
        print(f"❌ 404 Not Found — страница {PAGE_ID} не найдена или нет прав её видеть.")
        return 1
    if resp.status_code != 200:
        print(f"❌ Неожиданный статус {resp.status_code}.")
        print(f"   Тело ответа (первые 500 символов):\n{resp.text[:500]}")
        return 1

    # 200 OK — разбираем JSON.
    try:
        data = resp.json()
    except ValueError:
        print("❌ Ответ 200, но тело — не JSON. Возможно, прилетела HTML-страница логина.")
        print(f"   Первые 500 символов:\n{resp.text[:500]}")
        return 1

    title = data.get("title", "<нет title>")
    storage = data.get("body", {}).get("storage", {}).get("value")

    print("✅ Авторизация прошла, контент получен.\n")
    print(f"title: {title}")

    if storage is None:
        print("⚠️  body.storage отсутствует в ответе. Полученные ключи:", list(data.keys()))
        return 1

    print(f"\n--- body.storage (raw, первые 500 символов из {len(storage)}) ---")
    print(storage[:500])
    print("--- конец фрагмента ---")
    return 0


if __name__ == "__main__":
    sys.exit(main())
