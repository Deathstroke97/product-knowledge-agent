"""
chunker markdown -> чанки по семантическим секциям.

Принцип (см. ARCHITECTURE.md, ADR-007/ADR-011):
  - режем по заголовкам #..#### (это и есть границы секций; panel.title уже стал
    "## ...", expand.title — "**...**" ещё при парсинге, так что заголовок секции
    надёжно закодирован в #-уровнях);
  - каждая секция = один чанк; пустые секции-контейнеры (только заголовок, без тела)
    в чанки не идут, но их заголовок остаётся в breadcrumb для вложенных секций;
  - таблицы и code-блоки атомарны: при дроблении огромной секции НЕ режутся;
  - vision-описания приходят в тексте секции рядом с ![...](images/...) — остаются
    в том же чанке (картинка-ссылка липнет к предыдущему блоку при дроблении);
  - метаданные чанка — ТОЛЬКО из структуры (frontmatter + breadcrumb + домен +
    doc_type), без доп. LLM-прохода (ADR-008).

Размеры (символы): секция > MAX_CHARS дробится на части ~TARGET_CHARS по границам
блоков; неделимый блок (большая таблица/JSON) остаётся целым и логируется как
oversize; чанки < MIN_CHARS и > HARD_HUGE логируются как подозрительные.

Usage:
  python src/chunker.py <file.md|page_id>   # чанкинг одного файла -> чанки + статистика в stdout
  python src/chunker.py --all               # все .md в эпике -> сводная статистика
  # как модуль: from chunker import chunk_file -> list[dict]
"""

import os
import re
import sys
from pathlib import Path

from dotenv import load_dotenv

PROJECT_ROOT = Path(__file__).resolve().parent.parent
load_dotenv(PROJECT_ROOT / ".env")

# По умолчанию — демо-корпус из репозитория. Для своей выгрузки Confluence:
# CORPUS_DIR=data/confluence и EPIC_SLUG=<папка эпика>.
CONFLUENCE_DIR = PROJECT_ROOT / os.getenv("CORPUS_DIR", "data/demo")
EPIC_SLUG = os.getenv("EPIC_SLUG", "orbita-self-service")
DOMAIN = EPIC_SLUG  # домен = эпик
DOC_TYPE = "technical_requirement"

# Границы секций — только #/## (BOUNDARY_LEVEL=2). ###/#### НЕ начинают новый
# чанк, а остаются inline-подзаголовками внутри родительской секции. Иначе spec-
# страницы с дробной разметкой (### Навигация / #### Query params -> "Отсутствуют")
# рассыпаются на десятки 10-140-символьных огрызков без контекста (ADR-011).
BOUNDARY_LEVEL = 2

# Пороги размеров чанка в символах. Эмбеддер (text-embedding-3-small, 8191 токенов)
# вместит и большую секцию — дробим не из-за лимита модели, а ради точности ретрива.
TARGET_CHARS = 1500   # цель для части при дроблении большой секции
MAX_CHARS = 2200      # секция тела больше -> дробим по блокам
MIN_CHARS = 150       # тело меньше -> логируем как маленький (но сохраняем)
HARD_HUGE = 4000      # чанк больше -> логируем как подозрительно большой (неделимый блок)

_HEADING_RE = re.compile(r"^(#{1,4})\s+(.*\S)\s*$")
_IMAGE_RE = re.compile(r"^\s*!\[[^\]]*\]\([^)]*\)\s*$")
_FRONT_KV_RE = re.compile(r'^([A-Za-z_][A-Za-z0-9_]*):\s*"?(.*?)"?\s*$')

# чистка известных дефектов парсинга парсинга (вариант B: в чанкере, без ре-парсинга)
_UUID_RE = re.compile(
    r"^\s*[0-9a-fA-F]{8}-[0-9a-fA-F]{4}-[0-9a-fA-F]{4}-[0-9a-fA-F]{4}-[0-9a-fA-F]{12}\s*$")
_TASK_NUM_RE = re.compile(r"^\s*\d+\s*$")
_TASK_STATUS_RE = re.compile(r"^\s*(complete|incomplete)\s*$", re.IGNORECASE)
_DUP_LABEL_RE = re.compile(r"\*{4}[^*\n]+\*{2}::\*{2} ?")  # ****Epic**::** -линеаризатор


# ----------------------------------------------------------------- frontmatter

def parse_frontmatter(text):
    """YAML-frontmatter (простые key: "value") -> (meta dict, тело без frontmatter)."""
    if not text.startswith("---"):
        return {}, text
    end = text.find("\n---", 3)
    if end == -1:
        return {}, text
    block = text[3:end]
    body = text[end + 4:].lstrip("\n")
    meta = {}
    for line in block.splitlines():
        m = _FRONT_KV_RE.match(line.strip())
        if m:
            meta[m.group(1)] = m.group(2)
    return meta, body


def clean_markdown(text):
    """Снять известные дефекты парсинга парсинга (см. ARCHITECTURE), не трогая .md:
      #2 — повтор лейбла линеаризатора '****Epic**::**' в key-value таблицах;
      #1 — ac:task-list: bare-номер + UUID + complete/incomplete = шум, текст задачи
           оставляем. Внутри code-блоков не чистим (там UUID может быть осмысленным)."""
    text = _DUP_LABEL_RE.sub("", text)

    lines = text.split("\n")
    out = []
    in_fence = False
    i, n = 0, len(lines)
    while i < n:
        ln = lines[i]
        s = ln.lstrip()
        if s.startswith("```") or s.startswith("~~~"):
            in_fence = not in_fence
            out.append(ln)
            i += 1
            continue
        if not in_fence and _UUID_RE.match(ln):
            if out and _TASK_NUM_RE.match(out[-1]):
                out.pop()                       # bare-номер задачи перед UUID
            if i + 1 < n and _TASK_STATUS_RE.match(lines[i + 1]):
                i += 2                           # пропустить статус complete/incomplete
            else:
                i += 1
            continue
        out.append(ln)
        i += 1
    return "\n".join(out)


# ------------------------------------------------------------------- блоки/секции

def split_blocks(body):
    """Тело секции -> список блоков. Code-fence и pipe-таблица атомарны
    (внутри них пустые строки не рвут блок), image — отдельный блок-ссылка."""
    lines = body.split("\n")
    blocks = []           # каждый блок: dict(kind, lines)
    i, n = 0, len(lines)
    para = []

    def flush_para():
        nonlocal para
        if para:
            blocks.append({"kind": "para", "lines": para})
            para = []

    while i < n:
        line = lines[i]
        stripped = line.lstrip()

        # code fence
        if stripped.startswith("```") or stripped.startswith("~~~"):
            flush_para()
            marker = stripped[:3]
            buf = [line]
            i += 1
            while i < n:
                buf.append(lines[i])
                if lines[i].lstrip().startswith(marker):
                    i += 1
                    break
                i += 1
            blocks.append({"kind": "code", "lines": buf})
            continue

        # pipe-таблица — непрерывный ран строк, начинающихся с |
        if stripped.startswith("|"):
            flush_para()
            buf = []
            while i < n and lines[i].lstrip().startswith("|"):
                buf.append(lines[i])
                i += 1
            blocks.append({"kind": "table", "lines": buf})
            continue

        # ссылка на картинку (vision-evidence) — отдельный блок, липнет к предыдущему
        if _IMAGE_RE.match(line):
            flush_para()
            blocks.append({"kind": "image", "lines": [line]})
            i += 1
            continue

        # пустая строка — граница параграфа
        if not stripped:
            flush_para()
            i += 1
            continue

        para.append(line)
        i += 1

    flush_para()
    return blocks


def block_text(block):
    return "\n".join(block["lines"]).strip("\n")


def parse_sections(body, page_title):
    """Тело -> список секций. Границы — заголовки уровня <= BOUNDARY_LEVEL (#/##).
    Заголовки глубже (###/####) НЕ режут, а остаются inline-подзаголовками в теле
    (метки сохраняются для эмбеддинга). Breadcrumb секции = стек её #/##-предков;
    строка boundary-заголовка в тело НЕ включается — она уже в section_path."""
    lines = body.split("\n")
    sections = []      # dict(path: list[str], body_lines: list[str])
    stack = []         # list[(level, title)] — только boundary-заголовки
    current = None     # накапливаемые строки тела текущей секции

    def open_section(path):
        sec = {"path": list(path), "body_lines": []}
        sections.append(sec)
        return sec

    # преамбула до первого заголовка (на наших страницах пуста, но обрабатываем)
    current = open_section([])  # path=[] => section будет page_title

    for line in lines:
        m = _HEADING_RE.match(line)
        if m and len(m.group(1)) <= BOUNDARY_LEVEL:
            level = len(m.group(1))
            title = m.group(2).strip()
            while stack and stack[-1][0] >= level:
                stack.pop()
            stack.append((level, title))
            current = open_section([t for _, t in stack])
        else:
            current["body_lines"].append(line)  # текст или ###/#### -> inline

    # пустую преамбулу выкидываем
    out = []
    for sec in sections:
        body_text = "\n".join(sec["body_lines"]).strip()
        if not sec["path"] and not body_text:
            continue
        sec["body"] = body_text
        sec["section"] = sec["path"][-1] if sec["path"] else page_title
        sec["section_path"] = " > ".join(sec["path"]) if sec["path"] else page_title
        out.append(sec)
    return out


# ----------------------------------------------------------------- дробление

def pack_blocks(blocks):
    """Упаковка блоков секции в части ~TARGET_CHARS по границам блоков.
    Атомарный блok не режется. image-блок не открывает новую часть — липнет к
    текущей/предыдущей (vision рядом с контекстом)."""
    parts = []        # list[list[block]]
    cur = []
    cur_len = 0

    for blk in blocks:
        t = block_text(blk)
        blen = len(t)
        if blk["kind"] == "image" and cur:
            cur.append(blk)
            cur_len += blen
            continue
        if cur and cur_len + blen > TARGET_CHARS:
            parts.append(cur)
            cur = [blk]
            cur_len = blen
        else:
            cur.append(blk)
            cur_len += blen
    if cur:
        # image-хвост не должен висеть один — приклеить к предыдущей части
        if len(cur) == 1 and cur[0]["kind"] == "image" and parts:
            parts[-1].extend(cur)
        else:
            parts.append(cur)
    return parts


def assemble(blocks):
    return "\n\n".join(block_text(b) for b in blocks).strip()


# ----------------------------------------------------------------- сборка чанков

def _has_table(text):
    return any(ln.lstrip().startswith("|") for ln in text.split("\n"))


def _has_vision(text):
    return "](images/" in text


def chunk_markdown(md_text, source_file, domain=DOMAIN):
    """markdown -> список чанков (dict с метаданными + embed-текстом).
    Возвращает (chunks, warnings)."""
    meta, body = parse_frontmatter(md_text)
    body = clean_markdown(body)
    page_title = meta.get("title", source_file)
    page_id = meta.get("page_id", "")
    url = meta.get("url", "")
    doc_type = meta.get("doc_type", DOC_TYPE)

    sections = parse_sections(body, page_title)
    chunks, warnings = [], []
    idx = 0

    for sec in sections:
        sec_body = sec["body"]
        if not sec_body.strip():
            continue  # секция-контейнер (только заголовок) -> в breadcrumb потомков

        blocks = split_blocks(sec_body)
        if len(sec_body) <= MAX_CHARS:
            parts = [blocks]
        else:
            parts = pack_blocks(blocks)

        # маркер части (part/n_parts) — ТОЛЬКО метаданные; в section_path и в
        # embed-текст НЕ подставляем, чтобы он не шумел в эмбеддинге и не утёк в
        # ответ LLM. section_path всегда чистая хлебная крошка.
        n_parts = len(parts)
        section_path = sec["section_path"]
        for pi, part_blocks in enumerate(parts, start=1):
            part_body = assemble(part_blocks)
            if not part_body.strip():
                continue

            embed_text = f"Документ: {page_title}\nРаздел: {section_path}\n\n{part_body}"
            char_len = len(part_body)

            chunk = {
                "page_title": page_title,
                "page_id": page_id,
                "url": url,
                "section": sec["section"],
                "section_path": section_path,
                "domain": domain,
                "doc_type": doc_type,
                "source_file": source_file,
                "chunk_index": idx,
                "part": pi,
                "n_parts": n_parts,
                "has_table": _has_table(part_body),
                "has_vision": _has_vision(part_body),
                "char_len": char_len,
                "text": embed_text,
                "body": part_body,
            }
            chunks.append(chunk)
            idx += 1

            loc = section_path if n_parts == 1 else f"{section_path} [часть {pi}/{n_parts}]"
            if char_len > HARD_HUGE:
                warnings.append(
                    f"[HUGE]  {page_id} #{chunk['chunk_index']} {char_len} симв. — "
                    f"{loc} (неделимый блок?)")
            elif char_len < MIN_CHARS:
                warnings.append(
                    f"[SMALL] {page_id} #{chunk['chunk_index']} {char_len} симв. — {loc}")

    return chunks, warnings


def chunk_file(path, domain=DOMAIN):
    """Путь к .md -> (chunks, warnings). source_file = путь относительно репозитория."""
    path = Path(path)
    md_text = path.read_text(encoding="utf-8")
    try:
        source_file = str(path.resolve().relative_to(PROJECT_ROOT))
    except ValueError:
        source_file = path.name
    return chunk_markdown(md_text, source_file, domain=domain)


# ----------------------------------------------------------------- вывод/статистика

def _resolve_arg(arg):
    """page_id или путь -> Path к .md."""
    p = Path(arg)
    if p.exists():
        return p
    epic_dir = CONFLUENCE_DIR / EPIC_SLUG
    for f in epic_dir.glob("*.md"):
        head = f.read_text(encoding="utf-8")[:400]
        if f'page_id: "{arg}"' in head:
            return f
    raise SystemExit(f"Не нашёл .md для '{arg}' (ни путь, ни page_id)")


def print_chunks(chunks):
    for c in chunks:
        flags = []
        if c["has_table"]:
            flags.append("table")
        if c["has_vision"]:
            flags.append("vision")
        flag_s = (" [" + ",".join(flags) + "]") if flags else ""
        preview = " ".join(c["body"].split())[:160]
        part = "" if c["n_parts"] == 1 else f" (часть {c['part']}/{c['n_parts']})"
        print(f"\n#{c['chunk_index']:>2} | {c['char_len']:>4} симв.{flag_s}")
        print(f"     section_path: {c['section_path']}{part}")
        print(f"     preview: {preview}")


def print_stats(chunks, n_files):
    if not chunks:
        print("\nНет чанков.")
        return
    sizes = [c["char_len"] for c in chunks]
    n_vision = sum(1 for c in chunks if c["has_vision"])
    n_table = sum(1 for c in chunks if c["has_table"])
    print("\n" + "=" * 60)
    print("СТАТИСТИКА")
    print("=" * 60)
    print(f"  файлов:                {n_files}")
    print(f"  чанков:                {len(chunks)}")
    print(f"  средний размер:        {sum(sizes) // len(sizes)} симв.")
    print(f"  min / max размер:      {min(sizes)} / {max(sizes)} симв.")
    print(f"  чанков с vision:       {n_vision}")
    print(f"  чанков с таблицами:    {n_table}")


def main():
    args = sys.argv[1:]
    if not args:
        print(__doc__)
        return

    if args[0] == "--all":
        files = sorted((CONFLUENCE_DIR / EPIC_SLUG).glob("*.md"))
        all_chunks, all_warn = [], []
        for f in files:
            chunks, warnings = chunk_file(f)
            all_chunks.extend(chunks)
            all_warn.extend(warnings)
            print(f"{f.name}: {len(chunks)} чанков")
        if all_warn:
            print("\n--- WARNINGS (подозрительные чанки) ---")
            for w in all_warn:
                print(" ", w)
        print_stats(all_chunks, len(files))
    else:
        path = _resolve_arg(args[0])
        chunks, warnings = chunk_file(path)
        print(f"Файл: {path.name}")
        print_chunks(chunks)
        if warnings:
            print("\n--- WARNINGS (подозрительные чанки) ---")
            for w in warnings:
                print(" ", w)
        print_stats(chunks, 1)


if __name__ == "__main__":
    main()
