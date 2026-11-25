"""Нарезка документа на отдельные проверяемые фрагменты (требования).

Нарезка детерминированная: по заголовкам, пунктам списков, строкам таблиц, абзацам
и блокам кода. Так каждое требование получает стабильный ID и точную привязку к строкам
исходного файла — модель не может «потерять» или выдумать требование.
"""
from __future__ import annotations

import re

from .models import Document, Heading, Table, Unit

HEADING = re.compile(r"^(#{1,6})\s+(.*?)\s*#*\s*$")
BULLET = re.compile(r"^\s*(?:[-*+•]|\d{1,3}[.)])\s+(.*)$")
NUMBERED = re.compile(r"^\s*(\d{1,3})[.)]\s+")
TABLE_ROW = re.compile(r"^\s*\|.*\|\s*$")
TABLE_SEP = re.compile(r"^\s*\|?\s*:?-{2,}:?\s*(\|\s*:?-{2,}:?\s*)*\|?\s*$")
HR = re.compile(r"^\s*(-{3,}|\*{3,}|_{3,})\s*$")
FENCE = re.compile(r"^\s*(```|~~~)")

# «**Ф-1.** …», «**200.** …», «**Content-Type:** …»
BOLD_LABEL = re.compile(r"^\*\*\s*([^*]{1,24}?)\s*[.:)]?\s*\*\*")
# «Ф-1. …», «FR-12 …», «REQ1.2) …», «НФТ-3: …»
PLAIN_ID = re.compile(r"^((?:[A-ZА-ЯЁ]{1,8}-?|[A-Za-zА-Яа-яЁё]{1,8}-)\d+(?:\.\d+)*)[.):]?\s")

META_SECTIONS = ("ревью требований", "блок согласующих", "согласовани", "чек-лист", "чеклист",
                 "история изменений", "лист изменений")


def clean_md(s: str) -> str:
    s = re.sub(r"\*\*(.+?)\*\*", r"\1", s)
    s = re.sub(r"__(.+?)__", r"\1", s)
    s = re.sub(r"`([^`]*)`", r"\1", s)
    s = re.sub(r"\s+", " ", s)
    return s.strip()


def extract_src_id(text: str) -> str | None:
    t = text.strip()
    m = BOLD_LABEL.match(t)
    if m:
        return m.group(1).strip().rstrip(".:)")
    m = PLAIN_ID.match(t)
    if m:
        return m.group(1)
    return None


def split_cells(row: str) -> list[str]:
    row = row.strip()
    if row.startswith("|"):
        row = row[1:]
    if row.endswith("|"):
        row = row[:-1]
    return [clean_md(c) for c in re.split(r"(?<!\\)\|", row)]


def _starts_block(line: str) -> bool:
    st = line.strip()
    return bool(HEADING.match(st) or BULLET.match(line) or TABLE_ROW.match(line)
                or FENCE.match(line) or HR.match(st))


def segment(md: str, path: str = "", fmt: str = "markdown") -> Document:
    lines = md.splitlines()
    n = len(lines)
    units: list[Unit] = []
    tables: list[Table] = []
    headings: list[Heading] = []
    stack: list[tuple[int, str]] = []

    def section() -> str:
        return " › ".join(t for _, t in stack)

    def is_meta() -> bool:
        return any(any(k in t.lower() for k in META_SECTIONS) for _, t in stack)

    def add(kind, src, ls, le, text, **extra):
        text = text if kind == "code" else clean_md(text)
        if not text.strip() or re.fullmatch(r"[-—–_*=.\s]+", text):
            return
        if kind == "paragraph" and text.strip().lower() in ("или", "и", "либо", "or", "and"):
            return
        units.append(Unit(id="", src_id=src, section=section(),
                          kind="meta" if is_meta() else kind,
                          line_start=ls, line_end=le, text=text.strip(), **extra))

    i = 0
    while i < n:
        line = lines[i]
        st = line.strip()
        if not st or HR.match(st):
            i += 1
            continue

        m = HEADING.match(st)
        if m:
            level, title = len(m.group(1)), clean_md(m.group(2))
            while stack and stack[-1][0] >= level:
                stack.pop()
            stack.append((level, title))
            headings.append(Heading(level, title, i + 1))
            i += 1
            continue

        if FENCE.match(line):
            j = i + 1
            while j < n and not FENCE.match(lines[j]):
                j += 1
            add("code", "блок кода", i + 1, min(j + 1, n), "\n".join(lines[i + 1:j]))
            i = j + 1
            continue

        if TABLE_ROW.match(line):
            j = i
            while j < n and TABLE_ROW.match(lines[j]):
                j += 1
            block = list(range(i, j))
            header: list[str] = []
            data_idx = block
            if len(block) > 1 and TABLE_SEP.match(lines[block[1]]):
                header = split_cells(lines[block[0]])
                data_idx = block[2:]
            data_idx = [k for k in data_idx if not TABLE_SEP.match(lines[k])]
            table = Table(no=len(tables) + 1, section=section(), line_start=i + 1,
                          header=header, rows=[])
            tables.append(table)
            for r, k in enumerate(data_idx, 1):
                cells = split_cells(lines[k])
                table.rows.append((k + 1, cells))
                parts = []
                for c_i, c in enumerate(cells):
                    if not c:
                        continue
                    h = header[c_i] if c_i < len(header) else ""
                    parts.append(f"{h}: {c}" if h else c)
                key = cells[0] if len(header) == 2 and cells and cells[0] else None
                src = f"табл. {table.no}, стр. {r}" + (f" («{key}»)" if key else "")
                add("table_row", src, k + 1, k + 1, "; ".join(parts),
                    table_no=table.no, cells=cells, header=header)
            i = j
            continue

        b = BULLET.match(line)
        if b:
            j = i + 1
            body = [b.group(1)]
            while j < n and lines[j].strip() and not _starts_block(lines[j]):
                body.append(lines[j].strip())
                j += 1
            text = " ".join(body)
            num = NUMBERED.match(line)
            src = extract_src_id(text) or (f"п. {num.group(1)}" if num else "пункт списка")
            add("item", src, i + 1, j, text)
            i = j
            continue

        # абзац; новая строка с меткой («**401.** …») начинает новый фрагмент
        j = i
        body = []
        while j < n and lines[j].strip() and not _starts_block(lines[j]):
            if body and extract_src_id(lines[j]) and lines[j].strip().startswith("**"):
                break
            body.append(lines[j].strip())
            j += 1
        text = " ".join(body)
        add("paragraph", extract_src_id(text) or "абзац", i + 1, j, text)
        i = j

    for k, u in enumerate(units, 1):
        u.id = f"R-{k:03d}"

    title = next((h.title for h in headings if h.level == 1), None) or \
        next((h.title for h in headings), None) or (path.rsplit("/", 1)[-1] if path else "документ")
    return Document(path=path, fmt=fmt, text=md, lines=lines, title=title,
                    units=units, tables=tables, headings=headings)
