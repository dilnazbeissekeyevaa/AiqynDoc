"""Общие структуры данных агента."""
from __future__ import annotations

from dataclasses import dataclass, field, asdict
from typing import Optional


@dataclass
class Unit:
    """Один фрагмент документа, который агент проверяет как требование."""

    id: str                 # идентификатор в отчёте: R-001
    src_id: str             # идентификатор в документе: «Ф-1», «табл. 3, стр. 2», «абзац»
    section: str            # путь разделов: «Часть A › Функциональные требования»
    kind: str               # item | paragraph | table_row | code | meta
    line_start: int
    line_end: int
    text: str               # текст без markdown-разметки
    table_no: Optional[int] = None
    cells: list = field(default_factory=list)
    header: list = field(default_factory=list)

    @property
    def checkable(self) -> bool:
        return self.kind != "meta"

    def lines_label(self) -> str:
        if self.line_start == self.line_end:
            return str(self.line_start)
        return f"{self.line_start}–{self.line_end}"


@dataclass
class Table:
    no: int
    section: str
    line_start: int
    header: list
    rows: list              # список (номер строки в файле, ячейки)


@dataclass
class Heading:
    level: int
    title: str
    line: int


@dataclass
class Document:
    path: str
    fmt: str
    text: str               # нормализованный markdown, по которому идёт проверка
    lines: list
    title: str
    units: list
    tables: list
    headings: list


@dataclass
class Issue:
    """Одно найденное нарушение, привязанное к месту в документе."""

    scope: str              # requirement | set
    criterion: str          # ключ критерия, см. criteria.py
    severity: str           # critical | major | minor
    problem: str
    fix: str = ""
    unit_ids: list = field(default_factory=list)
    quotes: list = field(default_factory=list)      # цитаты из документа
    lines: list = field(default_factory=list)       # номера строк найденных цитат
    source: str = "llm"     # llm | rule:<имя правила>
    verified: bool = False

    def to_dict(self) -> dict:
        return asdict(self)
