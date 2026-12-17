"""
vision-классификация картинок при индексации.

Идём по готовым .md (data/confluence/{epic}/*.md), находим плейсхолдеры
[IMAGE_PLACEHOLDER: X], для каждого уникального:
  1. резолвим X -> скачиваемый URL (вложение страницы по имени ИЛИ полный URL);
  2. совсем мелкие (fileSize < порога) -> SKIP без vision (иконки/лого, экономия токенов);
  3. иначе скачиваем и прогоняем через мультимодальную Claude (НЕ OCR) с критерием:
     извлечь любую продуктовую информацию; декоративное/навигационное -> SKIP;
  4. KEEP -> (а) вписать текстовое описание вместо плейсхолдера (для RAG),
            (б) сохранить ОРИГИНАЛ в {epic}/images/ и оставить ссылку рядом (evidence);
     SKIP -> убрать плейсхолдер.
Каждое решение логируется (KEEP + что извлёк / SKIP + причина) для ручной проверки.

Usage:
  python src/enrich_images.py <page_id> --dry-run   # классификация+лог, .md НЕ трогаем
  python src/enrich_images.py <page_id>             # одна страница, с записью
  python src/enrich_images.py --all                 # все .md корпуса, с записью

Перегенерация: data/ гитигнорится; при необходимости откатить — заново
`python src/parse_page.py --all` вернёт плейсхолдеры.
"""

import base64
import os
import re
import sys
import time
from datetime import datetime
from pathlib import Path

import anthropic
import requests
from dotenv import load_dotenv

PROJECT_ROOT = Path(__file__).resolve().parent.parent
load_dotenv(PROJECT_ROOT / ".env")

CONFLUENCE_DIR = PROJECT_ROOT / "data" / "confluence"
LOG_DIR = PROJECT_ROOT / "data" / "_logs"

VISION_MODEL = "claude-sonnet-4-6"  # сильное vision, дешевле Opus; разовый прогон по ~30 картинкам
SKIP_SIZE_BYTES = 5000              # мельче -> иконка/декор, SKIP без vision
MAX_IMG_BYTES = 5_000_000           # лимит Anthropic на изображение
REQUEST_TIMEOUT = 60
RATE_LIMIT_SLEEP = 0.3

PLACEHOLDER_RE = re.compile(r"\[IMAGE_PLACEHOLDER: ([^\]]+)\]")

VISION_PROMPT = (
    "Это изображение из продуктовой документации (дизайн-макет экрана, диаграмма, "
    "скриншот, таблица). Извлеки ЛЮБУЮ информацию о продукте: тексты на экране, "
    "варианты выбора, условия, правила валидации, состояния и статусы, подписи полей, "
    "маски ввода, сообщения об ошибках, переходы между экранами.\n\n"
    "Если изображение чисто декоративное или навигационное (иконка, логотип, "
    "разделитель, пустой макет) и не несёт продуктовой информации — ответь РОВНО:\n"
    "SKIP: <короткая причина>\n\n"
    "Иначе ответь:\n"
    "KEEP: <подробное описание всего содержательного на изображении, по-русски>"
)

# ------------------------------------------------------------------- utils

def _slug_filename(name: str) -> str:
    from parse_page import slugify  # переиспользуем транслит/слаг
    stem, dot, ext = name.rpartition(".")
    if not dot:
        return slugify(name)
    return f"{slugify(stem)}.{ext.lower()}"


def _media_type(data: bytes) -> str | None:
    if data[:4] == b"\x89PNG":
        return "image/png"
    if data[:2] == b"\xff\xd8":
        return "image/jpeg"
    if data[:4] == b"GIF8":
        return "image/gif"
    if data[:4] == b"RIFF" and data[8:12] == b"WEBP":
        return "image/webp"
    return None


def read_frontmatter(text: str) -> dict:
    fm = {}
    m = re.match(r"---\n(.*?)\n---", text, re.DOTALL)
    if m:
        for line in m.group(1).splitlines():
            k, _, v = line.partition(":")
            fm[k.strip()] = v.strip().strip('"')
    return fm


# ------------------------------------------------------------- confluence

def get_creds() -> tuple[str, dict]:
    base = os.getenv("CONFLUENCE_URL", "").rstrip("/")
    pat = os.getenv("CONFLUENCE_PAT")
    if not base or not pat:
        sys.exit("❌ Нет CONFLUENCE_URL / CONFLUENCE_PAT в .env")
    return base, {"Authorization": f"Bearer {pat}"}


def _get(url: str, headers: dict, params: dict | None = None, attempts: int = 4):
    """GET с ретраями на сетевые сбои (VPN/Data Center могут моргать)."""
    last = None
    for i in range(attempts):
        try:
            r = requests.get(url, headers=headers, params=params or {}, timeout=REQUEST_TIMEOUT)
            r.raise_for_status()
            return r
        except (requests.exceptions.ConnectionError, requests.exceptions.Timeout) as exc:
            last = exc
            time.sleep(1.5 * (i + 1))
    raise last


def get_attachments(base: str, headers: dict, page_id: str) -> dict:
    """filename -> {download, size, media}."""
    out, path = {}, f"/rest/api/content/{page_id}/child/attachment"
    params = {"limit": 100}
    while path:
        time.sleep(RATE_LIMIT_SLEEP)
        r = _get(f"{base}{path}", headers, params)
        data = r.json()
        for a in data.get("results", []):
            ext = a.get("extensions", {})
            out[a.get("title", "")] = {
                "download": a.get("_links", {}).get("download", ""),
                "size": ext.get("fileSize", 0),
                "media": ext.get("mediaType", ""),
            }
        nxt = data.get("_links", {}).get("next")
        path, params = (nxt, {}) if nxt else (None, {})
    return out


def fetch_bytes(base: str, headers: dict, ref: str, attachments: dict) -> tuple[bytes, int]:
    """ref = полный URL или имя вложения. Возвращает (bytes, known_size_or_0)."""
    if ref.startswith("http"):
        url, known = ref, 0
    else:
        att = attachments.get(ref)
        if not att or not att["download"]:
            raise FileNotFoundError(f"вложение не найдено: {ref}")
        url, known = base + att["download"], att["size"]
    time.sleep(RATE_LIMIT_SLEEP)
    r = _get(url, headers)
    return r.content, known


# ----------------------------------------------------------------- vision

def classify(client, data: bytes, media_type: str) -> tuple[str, str]:
    """-> ('KEEP'|'SKIP', text)."""
    b64 = base64.standard_b64encode(data).decode()
    msg = client.messages.create(
        model=VISION_MODEL,
        max_tokens=1024,
        messages=[{"role": "user", "content": [
            {"type": "image", "source": {"type": "base64", "media_type": media_type, "data": b64}},
            {"type": "text", "text": VISION_PROMPT},
        ]}],
    )
    text = "".join(b.text for b in msg.content if b.type == "text").strip()
    if text.upper().startswith("SKIP"):
        return "SKIP", text.split(":", 1)[-1].strip()
    return "KEEP", text.split(":", 1)[-1].strip() if text.upper().startswith("KEEP") else text


# --------------------------------------------------------------- per-page

def process_md(md_path: Path, base: str, headers: dict, client, dry_run: bool, log) -> dict:
    text = md_path.read_text(encoding="utf-8")
    fm = read_frontmatter(text)
    page_id = fm.get("page_id", "")
    refs = list(dict.fromkeys(PLACEHOLDER_RE.findall(text)))  # уникальные, в порядке появления
    if not refs:
        return {"kept": 0, "skipped": 0, "errors": 0}

    attachments = get_attachments(base, headers, page_id) if page_id else {}
    images_dir = md_path.parent / "images"
    stats = {"kept": 0, "skipped": 0, "errors": 0}
    replacements: dict[str, str] = {}

    for ref in refs:
        short = ref.split("/")[-1].split("?")[0]
        try:
            data, known = fetch_bytes(base, headers, ref, attachments)
        except Exception as exc:  # noqa: BLE001 — не падаем на одной картинке
            log(f"ERROR  [{page_id}] {short}: {exc}")
            stats["errors"] += 1
            continue

        size = known or len(data)
        if size < SKIP_SIZE_BYTES:
            log(f"SKIP   [{page_id}] {short} | мелкая ({size} б) -> без vision")
            replacements[ref] = ""
            stats["skipped"] += 1
            continue
        if len(data) > MAX_IMG_BYTES:
            log(f"SKIP   [{page_id}] {short} | слишком большая ({len(data)} б) для vision")
            replacements[ref] = ""
            stats["skipped"] += 1
            continue
        media = _media_type(data)
        if not media:
            log(f"SKIP   [{page_id}] {short} | не изображение (magic {data[:8].hex()})")
            replacements[ref] = ""
            stats["skipped"] += 1
            continue

        decision, desc = classify(client, data, media)
        if decision == "SKIP":
            log(f"SKIP   [{page_id}] {short} | vision: {desc[:90]}")
            replacements[ref] = ""
            stats["skipped"] += 1
            continue

        # KEEP: сохранить оригинал + описание + ссылку
        saved_name = f"{page_id}_{_slug_filename(short)}"
        if not dry_run:
            images_dir.mkdir(parents=True, exist_ok=True)
            (images_dir / saved_name).write_bytes(data)
        replacements[ref] = f"{desc}\n\n![{short}](images/{saved_name})"
        log(f"KEEP   [{page_id}] {short} ({size} б) -> images/{saved_name} | {desc[:80]}")
        stats["kept"] += 1

    if not dry_run and replacements:
        def _sub(m):
            return replacements.get(m.group(1), m.group(0))
        text = PLACEHOLDER_RE.sub(_sub, text)
        text = re.sub(r"\n{3,}", "\n\n", text)
        md_path.write_text(text, encoding="utf-8")

    return stats


# -------------------------------------------------------------------- main

def main() -> int:
    args = sys.argv[1:]
    if not args:
        print(__doc__)
        return 1
    dry_run = "--dry-run" in args
    targets = [a for a in args if not a.startswith("--")]

    if not os.getenv("ANTHROPIC_API_KEY"):
        sys.exit("❌ Нет ANTHROPIC_API_KEY в .env (нужен для vision).")
    client = anthropic.Anthropic()
    base, headers = get_creds()

    # какие .md обрабатываем
    md_files = sorted(CONFLUENCE_DIR.rglob("*.md"))
    if "--all" not in args:
        if not targets:
            sys.exit("Укажи page_id или --all")
        md_files = [f for f in md_files if read_frontmatter(f.read_text(encoding="utf-8")).get("page_id") in targets]
        if not md_files:
            sys.exit(f"Не нашёл .md с page_id {targets}")

    LOG_DIR.mkdir(parents=True, exist_ok=True)
    log_path = LOG_DIR / f"image_decisions_{datetime.now():%Y%m%d_%H%M%S}.log"
    log_lines = []

    def log(line: str):
        print(line)
        log_lines.append(line)

    print(f"{'DRY-RUN' if dry_run else 'ЗАПИСЬ'} | модель: {VISION_MODEL} | файлов: {len(md_files)}\n")
    total = {"kept": 0, "skipped": 0, "errors": 0}
    for md in md_files:
        s = process_md(md, base, headers, client, dry_run, log)
        for k in total:
            total[k] += s[k]

    log(f"\nИТОГО: KEEP={total['kept']} SKIP={total['skipped']} ERROR={total['errors']}")
    log_path.write_text("\n".join(log_lines), encoding="utf-8")
    print(f"\nлог: {log_path.relative_to(PROJECT_ROOT)}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
