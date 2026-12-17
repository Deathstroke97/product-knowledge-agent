"""
парсинг Confluence storage-формата в markdown.

Карта макросов (resolve до markdownify):
  ac:layout / -section / -cell / rich-text-body  -> unwrap (линейный порядок)
  <h1>-<h4>                                       -> markdownify -> #..####
  <table>                                         -> markdownify -> md-таблица (целиком)
  panel  (title + body)                           -> "## title" + контент тела
  expand (title + body)                           -> "**title**" + контент (РАСКРЫВАЕМ)
  code   (<ac:plain-text-body><![CDATA[..]]>)     -> ```lang ... ``` (через токен)
  ac:image + ri:attachment                        -> [IMAGE_PLACEHOLDER: file] (через токен)
  status (colour + title)                         -> **title**
  jira   (key)                                    -> `KEY`
  toc                                             -> выкинуть
  ac:link / ri:url                                -> текст/URL

Usage:
  python src/parse_page.py <page_id>   # тест: парс одной страницы -> data/_preview/<id>.md + stdout
  python src/parse_page.py --all       # все из SELECTED_PAGES -> data/confluence/<epic>/<story>.md
"""

import os
import re
import sys
import time
from pathlib import Path

import requests
from bs4 import BeautifulSoup
from dotenv import load_dotenv
from markdownify import markdownify as md

PROJECT_ROOT = Path(__file__).resolve().parent.parent
load_dotenv(PROJECT_ROOT / ".env")

# page_id через запятую; выбрать помогает probe_pages.py
SELECTED_PAGES = [p.strip() for p in os.getenv("SELECTED_PAGES", "").split(",") if p.strip()]

REQUEST_TIMEOUT = 30
RATE_LIMIT_SLEEP = 0.3
DOC_TYPE = "technical_requirement"  # пойдёт в метаданные при парсинге

# единые опции markdownify (используем и для всего документа, и для ячеек таблиц)
MD_OPTS = dict(heading_style="ATX", bullets="-",
               escape_asterisks=False, escape_underscores=False)

# ---------------------------------------------------------------- транслит/слаг

_RU = {
    "а": "a", "б": "b", "в": "v", "г": "g", "д": "d", "е": "e", "ё": "e",
    "ж": "zh", "з": "z", "и": "i", "й": "i", "к": "k", "л": "l", "м": "m",
    "н": "n", "о": "o", "п": "p", "р": "r", "с": "s", "т": "t", "у": "u",
    "ф": "f", "х": "h", "ц": "c", "ч": "ch", "ш": "sh", "щ": "sch", "ъ": "",
    "ы": "y", "ь": "", "э": "e", "ю": "yu", "я": "ya",
}


def slugify(text: str, maxlen: int = 60) -> str:
    text = "".join(_RU.get(ch, ch) for ch in text.lower())
    text = re.sub(r"[^a-z0-9]+", "-", text).strip("-")
    return text[:maxlen].strip("-") or "page"


# ----------------------------------------------------------------------- API

def api_get(base_url: str, headers: dict, path: str, params: dict | None = None) -> dict:
    time.sleep(RATE_LIMIT_SLEEP)
    resp = requests.get(
        f"{base_url}{path}", headers=headers, params=params or {}, timeout=REQUEST_TIMEOUT
    )
    resp.raise_for_status()
    return resp.json()


def fetch_page(base_url: str, headers: dict, page_id: str) -> dict:
    data = api_get(
        base_url, headers, f"/rest/api/content/{page_id}",
        {"expand": "body.storage,space,ancestors,version"},
    )
    ancestors = data.get("ancestors", [])
    parent = ancestors[-1] if ancestors else {}
    links = data.get("_links", {})
    base = links.get("base") or base_url
    return {
        "page_id": page_id,
        "title": data.get("title", ""),
        "storage": data.get("body", {}).get("storage", {}).get("value", ""),
        "space": data.get("space", {}).get("key", ""),
        "parent_id": parent.get("id", ""),
        "parent_title": parent.get("title", ""),
        "url": base + links.get("webui", ""),
        "last_updated": data.get("version", {}).get("when", ""),
    }


# ----------------------------------------------------- резолв макросов в soup

def _param(macro, name: str) -> str:
    """Текст direct-child параметра ac:parameter[ac:name=name]."""
    p = macro.find("ac:parameter", attrs={"ac:name": name}, recursive=False)
    return p.get_text().strip() if p else ""


def _code_text(macro) -> str:
    body = macro.find("ac:plain-text-body")
    txt = body.get_text() if body else ""
    if not txt.strip():  # CDATA мог не распарситься — берём из сырого
        m = re.search(r"<!\[CDATA\[(.*?)\]\]>", str(macro), re.DOTALL)
        txt = m.group(1) if m else ""
    return txt


# ----------------------------------------------- линеаризация тяжёлых таблиц

def _own_rows(table) -> list:
    """Только строки самой таблицы, без строк вложенных таблиц."""
    return [tr for tr in table.find_all("tr") if tr.find_parent("table") is table]


def _cell_is_rich(cell) -> bool:
    """Ячейка с блочным контентом, который ломает pipe-таблицу."""
    if cell.find(["table", "ul", "ol", "pre", "br", "h1", "h2", "h3", "h4", "h5", "h6"]):
        return True
    if len(cell.find_all("p", recursive=False)) > 1:
        return True
    return bool(re.search(r"@@(CODE|TABLE)\d+@@", cell.get_text()))


def _table_is_complex(table) -> bool:
    return any(_cell_is_rich(c) for c in table.find_all(["td", "th"]))


def _cell_md(cell) -> str:
    return md(cell.decode_contents(), **MD_OPTS).strip()


def _linearize_table(table) -> str:
    """Тяжёлую таблицу -> последовательные блоки `**Заголовок:** значение`."""
    rows = _own_rows(table)
    if not rows:
        return ""
    # заголовок — ТОЛЬКО из собственной структуры таблицы, не из вложенных
    thead = table.find("thead", recursive=False)
    if thead:
        hrow = thead.find("tr")
    elif rows[0].find("th", recursive=False):
        hrow = rows[0]
    else:
        hrow = None
    headers = [_cell_md(c) for c in hrow.find_all(["th", "td"], recursive=False)] if hrow else []
    data_rows = [r for r in rows if r is not hrow]

    blocks = []
    for r in data_rows:
        parts = []
        for i, c in enumerate(r.find_all(["td", "th"], recursive=False)):
            val = _cell_md(c)
            if not val:
                continue
            label = headers[i].strip() if i < len(headers) else ""
            label = re.sub(r"^\*\*(.+?)\*\*$", r"\1", label)  # снять обрамляющий жирный
            if label:
                # code/table-токены развернутся в блок -> значение с новой строки
                is_block = ("\n" in val or len(val) > 80
                            or bool(re.search(r"@@(CODE|TABLE)\d+@@", val)))
                sep = "\n\n" if is_block else " "
                parts.append(f"**{label}:**{sep}{val}")
            else:
                parts.append(val)
        if parts:
            blocks.append("\n\n".join(parts))
    return "\n\n".join(blocks)


def linearize_tables(soup) -> list[str]:
    """Тяжёлые таблицы -> токены @@TABLE{i}@@, изнутри наружу. Простые не трогаем."""
    table_blocks: list[str] = []
    for _ in range(500):  # страховка от зацикливания
        target = None
        for t in soup.find_all("table"):
            if not _table_is_complex(t):
                continue
            if any(_table_is_complex(d) for d in t.find_all("table")):
                continue  # сперва вложенные тяжёлые таблицы
            target = t
            break
        if target is None:
            break
        table_blocks.append(_linearize_table(target))
        token = soup.new_tag("p")
        token.string = f"@@TABLE{len(table_blocks) - 1}@@"
        target.replace_with(token)
    return table_blocks


# ----------------------------------------------------- резолв макросов в soup

def resolve_macros(soup: BeautifulSoup) -> tuple[list, list, list]:
    """Превращает Confluence-макросы в чистый HTML + токены для code/image/table.
    Возвращает (code_blocks, image_files, table_blocks) для пост-подстановки."""
    code_blocks: list[tuple[str, str]] = []
    image_files: list[str] = []

    # toc — выкинуть
    for m in soup.find_all("ac:structured-macro", attrs={"ac:name": "toc"}):
        m.decompose()

    # code -> токен (вырезаем до markdownify, чтобы не поломать CDATA)
    for m in soup.find_all("ac:structured-macro", attrs={"ac:name": "code"}):
        lang = _param(m, "language")
        code_blocks.append((lang, _code_text(m)))
        token = soup.new_tag("p")
        token.string = f"@@CODE{len(code_blocks) - 1}@@"
        m.replace_with(token)

    # status -> **title**
    for m in soup.find_all("ac:structured-macro", attrs={"ac:name": "status"}):
        t = _param(m, "title")
        if t:
            strong = soup.new_tag("strong")
            strong.string = t
            m.replace_with(strong)
        else:
            m.decompose()

    # jira -> `KEY`
    for m in soup.find_all("ac:structured-macro", attrs={"ac:name": "jira"}):
        key = _param(m, "key")
        if key:
            code = soup.new_tag("code")
            code.string = key
            m.replace_with(code)
        else:
            m.decompose()

    # картинки -> токен (плейсхолдер; vision на Шаге 4)
    for img in soup.find_all("ac:image"):
        att = img.find("ri:attachment")
        url = img.find("ri:url")
        name = ""
        if att and att.get("ri:filename"):
            name = att.get("ri:filename")
        elif url and url.get("ri:value"):
            name = url.get("ri:value")
        if name:
            image_files.append(name)
            token = soup.new_tag("p")
            token.string = f"@@IMG{len(image_files) - 1}@@"
            img.replace_with(token)
        else:
            img.decompose()

    # ссылки -> текст
    for link in soup.find_all("ac:link"):
        body = link.find("ac:link-body")
        text = body.get_text().strip() if body else ""
        if not text:
            pg = link.find("ri:page")
            if pg and pg.get("ri:content-title"):
                text = pg.get("ri:content-title")
        link.replace_with(text or "")
    for u in soup.find_all("ri:url"):
        u.replace_with(u.get("ri:value", ""))

    # panel -> "## title" + тело
    for m in soup.find_all("ac:structured-macro", attrs={"ac:name": "panel"}):
        _resolve_container(soup, m, heading_tag="h2")

    # expand -> "**title**" + тело (РАСКРЫВАЕМ содержимое)
    for m in soup.find_all("ac:structured-macro", attrs={"ac:name": "expand"}):
        _resolve_container(soup, m, heading_tag=None)

    # любые прочие макросы -> сохранить содержимое тела, метаданные выкинуть
    for m in soup.find_all("ac:structured-macro"):
        _resolve_container(soup, m, heading_tag=None, title_param=None)

    # снять оставшиеся обёртки
    for name in ["ac:layout", "ac:layout-section", "ac:layout-cell",
                 "ac:rich-text-body", "ac:plain-text-body"]:
        for t in soup.find_all(name):
            t.unwrap()
    for t in soup.find_all("ac:parameter"):
        t.decompose()

    # тяжёлые таблицы -> линеаризованные блоки (после резолва всех макросов)
    table_blocks = linearize_tables(soup)

    return code_blocks, image_files, table_blocks


def _has_content(node) -> bool:
    """Есть ли в узле осмысленное содержимое (текст/токен/таблица/картинка)."""
    if node is None:
        return False
    if node.get_text(strip=True):  # текст или токен @@CODE/@@IMG@@
        return True
    return node.find(["table", "img", "ac:image"]) is not None


def _resolve_container(soup, macro, heading_tag, title_param="title"):
    """Заголовок из title (если есть И тело непустое) + раскрыть rich-text-body."""
    title = _param(macro, title_param) if title_param else ""
    for p in macro.find_all("ac:parameter", recursive=False):
        p.decompose()
    body = macro.find("ac:rich-text-body", recursive=False)
    if title and _has_content(body):  # пустые секции (напр. panel вокруг toc) — без заголовка
        if heading_tag:
            h = soup.new_tag(heading_tag)
            h.string = title
            macro.insert_before(h)
        else:
            p = soup.new_tag("p")
            strong = soup.new_tag("strong")
            strong.string = title
            p.append(strong)
            macro.insert_before(p)
    if body:
        body.unwrap()
    macro.unwrap()


# ------------------------------------------------------ storage -> markdown

def storage_to_markdown(storage: str) -> tuple[str, list[str]]:
    soup = BeautifulSoup(storage, "html.parser")
    code_blocks, image_files, table_blocks = resolve_macros(soup)

    markdown = md(str(soup), **MD_OPTS)

    # фикс-пойнт: блоки таблиц сами содержат токены code/img/table -> повторяем
    for _ in range(50):
        before = markdown
        for i, blk in enumerate(table_blocks):
            markdown = markdown.replace(f"@@TABLE{i}@@", blk)
        for i, (lang, code) in enumerate(code_blocks):
            markdown = markdown.replace(f"@@CODE{i}@@", f"```{lang}\n{code.strip()}\n```")
        for i, name in enumerate(image_files):
            markdown = markdown.replace(f"@@IMG{i}@@", f"[IMAGE_PLACEHOLDER: {name}]")
        if markdown == before:
            break

    markdown = markdown.replace("\xa0", " ")
    markdown = re.sub(r"[ \t]+\n", "\n", markdown)
    markdown = re.sub(r"\n{3,}", "\n\n", markdown).strip() + "\n"
    return markdown, image_files


def build_frontmatter(meta: dict) -> str:
    def q(v):
        return '"' + str(v).replace("\\", "\\\\").replace('"', '\\"') + '"'

    return (
        "---\n"
        f"title: {q(meta['title'])}\n"
        f"page_id: {q(meta['page_id'])}\n"
        f"parent_id: {q(meta['parent_id'])}\n"
        f"url: {q(meta['url'])}\n"
        f"space: {q(meta['space'])}\n"
        f"last_updated: {q(meta['last_updated'])}\n"
        f"doc_type: {q(DOC_TYPE)}\n"
        "---\n\n"
    )


# ------------------------------------------------------------------- runner

def get_creds() -> tuple[str, dict]:
    base_url = os.getenv("CONFLUENCE_URL", "").rstrip("/")
    pat = os.getenv("CONFLUENCE_PAT")
    if not base_url or not pat:
        print("❌ Нет CONFLUENCE_URL / CONFLUENCE_PAT в .env")
        sys.exit(1)
    return base_url, {"Authorization": f"Bearer {pat}", "Accept": "application/json"}


def parse_one(base_url, headers, page_id: str, write_to: Path | None) -> dict:
    meta = fetch_page(base_url, headers, page_id)
    markdown, images = storage_to_markdown(meta["storage"])
    content = build_frontmatter(meta) + markdown
    if write_to:
        write_to.parent.mkdir(parents=True, exist_ok=True)
        write_to.write_text(content, encoding="utf-8")
    return {"meta": meta, "content": content, "images": images}


def main() -> int:
    if len(sys.argv) < 2:
        print(__doc__)
        return 1
    base_url, headers = get_creds()
    arg = sys.argv[1]

    if arg == "--all":
        if not SELECTED_PAGES:
            sys.exit("Задайте SELECTED_PAGES в .env (page_id через запятую)")
        for pid in SELECTED_PAGES:
            res = parse_one(base_url, headers, pid, write_to=None)
            meta = res["meta"]
            epic_slug = slugify(meta["parent_title"] or "epic")
            out = PROJECT_ROOT / "data" / "confluence" / epic_slug / f"{slugify(meta['title'])}.md"
            out.parent.mkdir(parents=True, exist_ok=True)
            out.write_text(res["content"], encoding="utf-8")
            print(f"✅ [{pid}] {meta['title'][:50]}")
            print(f"     -> {out.relative_to(PROJECT_ROOT)}  "
                  f"({len(res['content'])} симв., картинок: {len(res['images'])})")
        return 0

    # тест одной страницы -> preview + stdout
    preview = PROJECT_ROOT / "data" / "_preview" / f"{arg}.md"
    res = parse_one(base_url, headers, arg, write_to=preview)
    print(f"✅ preview: {preview.relative_to(PROJECT_ROOT)}  "
          f"(картинок-плейсхолдеров: {len(res['images'])})\n")
    print(res["content"])
    return 0


if __name__ == "__main__":
    sys.exit(main())
