"""Чтение входного документа (Markdown, TXT, PDF, DOCX) и приведение к Markdown."""
from __future__ import annotations

import re
import statistics
from pathlib import Path


class IngestError(Exception):
    pass


SUPPORTED = (".md", ".markdown", ".txt", ".pdf", ".docx")


def load_document(path: str) -> tuple[str, str]:
    """Возвращает (текст в markdown, исходный формат)."""
    p = Path(path)
    if not p.exists():
        raise IngestError(f"Файл не найден: {p}")
    ext = p.suffix.lower()
    if ext in (".md", ".markdown", ".txt", ""):
        return _read_text(p), "markdown"
    if ext == ".pdf":
        return _pdf_to_markdown(p), "pdf"
    if ext == ".docx":
        return _docx_to_markdown(p), "docx"
    raise IngestError(f"Формат {ext} не поддерживается. Поддерживаются: {', '.join(SUPPORTED)}")


def _read_text(p: Path) -> str:
    raw = p.read_bytes()
    for enc in ("utf-8-sig", "cp1251"):
        try:
            return raw.decode(enc).replace("\r\n", "\n")
        except UnicodeDecodeError:
            continue
    return raw.decode("utf-8", errors="replace")


# ---------------------------------------------------------------- PDF

def _md_table(rows: list) -> list[str]:
    rows = [[(c or "").replace("\n", " ").replace("|", "/").strip() for c in r] for r in rows if r]
    rows = [r for r in rows if any(r)]
    if not rows:
        return []
    width = max(len(r) for r in rows)
    rows = [r + [""] * (width - len(r)) for r in rows]
    out = ["| " + " | ".join(rows[0]) + " |", "| " + " | ".join([":---"] * width) + " |"]
    out += ["| " + " | ".join(r) + " |" for r in rows[1:]]
    return [""] + out + [""]


def _pdf_to_markdown(p: Path) -> str:
    try:
        import pdfplumber
    except ImportError:
        return _pdf_pypdf(p)

    out: list[str] = []
    with pdfplumber.open(str(p)) as pdf:
        sizes = [round(c["size"], 1) for page in pdf.pages for c in page.chars if c["text"].strip()]
        if not sizes:
            raise IngestError("В PDF нет текстового слоя (скан). Нужен PDF с текстом или OCR.")
        body = statistics.median(sizes)
        heading_sizes = sorted({s for s in sizes if s >= body * 1.15}, reverse=True)

        last_table_width = None
        for page in pdf.pages:
            x0, top, x1, bottom = page.bbox
            tables = sorted(page.find_tables(), key=lambda t: t.bbox[1])
            regions = []
            y = top
            for t in tables:
                if t.bbox[1] > y + 1:
                    regions.append(("text", page.crop((x0, y, x1, t.bbox[1]))))
                regions.append(("table", t))
                y = max(y, t.bbox[3])
            if y < bottom - 1:
                regions.append(("text", page.crop((x0, y, x1, bottom))))

            first_on_page = True
            for kind, obj in regions:
                if kind == "table":
                    rows = obj.extract()
                    width = max((len(r) for r in rows), default=0)
                    # продолжение таблицы с прошлой страницы: без новой шапки
                    if first_on_page and last_table_width == width and rows:
                        while out and not out[-1].strip():
                            out.pop()
                        out += _md_table([["·"] * width] + rows)[3:]
                    else:
                        out += _md_table(rows)
                    last_table_width = width
                    first_on_page = False
                    continue
                if obj.extract_text().strip():
                    first_on_page = False
                    last_table_width = None
                prev_bottom = None
                for line in obj.extract_text_lines(strip=True):
                    text = line["text"].strip()
                    chars = [c for c in line["chars"] if c["text"].strip()]
                    if not text or not chars:
                        continue
                    size = round(max(c["size"] for c in chars), 1)
                    bold = all("bold" in c["fontname"].lower() for c in chars)
                    gap = (line["top"] - prev_bottom) if prev_bottom is not None else 0
                    prev_bottom = line["bottom"]
                    if size in heading_sizes:
                        level = min(heading_sizes.index(size) + 1, 4)
                        out += ["", "#" * level + " " + text, ""]
                    elif bold and len(text) < 90 and not text.endswith((".", ",", ";")):
                        out += ["", "#" * min(len(heading_sizes) + 1, 5) + " " + text, ""]
                    else:
                        if gap > size * 0.9:
                            out.append("")
                        text = re.sub(r"^[•●▪◦]\s*", "* ", text)
                        out.append(text)
            out.append("")
    return re.sub(r"\n{3,}", "\n\n", "\n".join(out)).strip() + "\n"


def _pdf_pypdf(p: Path) -> str:
    try:
        from pypdf import PdfReader
    except ImportError as e:
        raise IngestError("Для PDF установите pdfplumber: pip install pdfplumber") from e
    reader = PdfReader(str(p))
    return "\n\n".join((page.extract_text() or "") for page in reader.pages)


# ---------------------------------------------------------------- DOCX

def _docx_to_markdown(p: Path) -> str:
    try:
        import docx
        from docx.table import Table
        from docx.text.paragraph import Paragraph
    except ImportError as e:
        raise IngestError("Для DOCX установите python-docx: pip install python-docx") from e

    d = docx.Document(str(p))
    out: list[str] = []
    for child in d.element.body.iterchildren():
        tag = child.tag.rsplit("}", 1)[-1]
        if tag == "p":
            para = Paragraph(child, d)
            text = para.text.strip()
            if not text:
                out.append("")
                continue
            style = (para.style.name if para.style is not None else "").lower()
            m = re.match(r"(heading|заголовок)\s*(\d)", style)
            is_list = "list" in style or "спис" in style or (
                child.pPr is not None and child.pPr.numPr is not None)
            if style == "title":
                out += ["", "# " + text, ""]
            elif m:
                out += ["", "#" * min(int(m.group(2)), 6) + " " + text, ""]
            elif is_list:
                out.append("* " + text)
            else:
                out += [text, ""]
        elif tag == "tbl":
            table = Table(child, d)
            rows = []
            for row in table.rows:
                cells, last = [], None
                for cell in row.cells:
                    # объединённые ячейки python-docx отдаёт повторно — убираем дубли
                    if cell._tc is last:
                        continue
                    last = cell._tc
                    cells.append(cell.text.strip())
                rows.append(cells)
            out += _md_table(rows)
    return re.sub(r"\n{3,}", "\n\n", "\n".join(out)).strip() + "\n"
