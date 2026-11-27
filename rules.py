"""Детерминированные проверки без LLM.

Это «линтер» требований: дешёвые и стабильные правила, которые ловят типовые дефекты
(пустые поля, расплывчатые слова, незаполненный шаблон, разные единицы измерения и т.д.).
Их результат не зависит от модели и одинаков при каждом прогоне.
"""
from __future__ import annotations

import re

from .models import Document, Issue

VAGUE_PATTERNS = [
    r"быстр\w*", r"оперативн\w*", r"своевременн\w*", r"удобн\w*", r"интуитивн\w*",
    r"эффективн\w*", r"оптимальн\w*", r"достаточн\w*", r"гибк\w*", r"современн\w*",
    r"надёжн\w*", r"надежн\w*", r"и т\.\s?[пд]\.", r"и так далее", r"и прочее", r"и др\.",
    r"и далее", r"по возможности", r"при необходимости", r"как правило", r"обычно",
    r"в основном", r"некоторы\w*", r"различн\w*", r"соответствующ\w*", r"и\s*/\s*или",
    r"желательно", r"может быть", r"возможно", r"нормальн\w*", r"приемлем\w*",
    r"user-friendly", r"etc\.?", r"минимальн\w* задержк\w*", r"максимально",
]
VAGUE_RE = re.compile(r"(?<![\w-])(" + "|".join(VAGUE_PATTERNS) + r")(?![\w-])", re.IGNORECASE)

PLACEHOLDER_VALUES = {"—", "-", "–", "tbd", "todo", "?", "н/д", "n/a", "нет данных", "...", "…"}
PLACEHOLDER_INLINE = re.compile(r"([A-Za-zА-Яа-яЁё][\w\-]{0,20}(?: [\w\-]{1,20})?):\s*[—–]\s*(?=$|[.;|,])")
TBD_RE = re.compile(r"(?<![\w])(TBD|TODO|уточняется|будет определено|будет уточнено|"
                    r"заполня\w+ (позже|тестировщик\w*|аналитик\w*|разработчик\w*))(?![\w])",
                    re.IGNORECASE)
TEMPLATE_CHOICE = re.compile(r"^(да|нет)(\s*/\s*(да|нет|не требуется))+$", re.IGNORECASE)
WRITE_WORDS = re.compile(r"save|create|update|delete|remove|set[A-Z]|сохран\w*|созда\w*|"
                         r"измен\w*|обнов\w*|удал\w*|запис\w*", re.IGNORECASE)


def _issue(**kw) -> Issue:
    kw.setdefault("verified", True)
    return Issue(**kw)


def run_rules(doc: Document) -> list[Issue]:
    issues: list[Issue] = []
    checkable = [u for u in doc.units if u.checkable]

    # 1. Расплывчатые формулировки
    for u in checkable:
        if u.kind == "code":
            continue
        found = sorted({m.group(1).lower() for m in VAGUE_RE.finditer(u.text)})
        if found:
            quote = next(m.group(0) for m in VAGUE_RE.finditer(u.text))
            sentence = _sentence_with(u.text, quote)
            issues.append(_issue(
                scope="requirement", criterion="unambiguous", severity="minor",
                unit_ids=[u.id], quotes=[sentence], source="rule:vague-words",
                problem=f"Расплывчатые слова без измеримого значения: {', '.join('«'+f+'»' for f in found)}.",
                fix="Заменить на конкретный перечень или измеримое значение."))

    # 2. Пустые значения и заглушки
    for u in checkable:
        if u.kind == "table_row" and u.cells:
            empty_cols = [u.header[k] if k < len(u.header) else f"столбец {k+1}"
                          for k, c in enumerate(u.cells) if c.strip().lower() in PLACEHOLDER_VALUES]
            if empty_cols and u.cells[0].strip().lower() not in PLACEHOLDER_VALUES:
                key_value = len(u.cells) <= 2
                issues.append(_issue(
                    scope="requirement", criterion="complete" if key_value else "unambiguous",
                    severity="major" if key_value else "minor",
                    unit_ids=[u.id], quotes=[" | ".join(c for c in u.cells if c)],
                    source="rule:placeholder",
                    problem=(f"Поле «{u.cells[0]}» не заполнено (стоит прочерк)." if key_value else
                             f"Прочерк в столбце {', '.join('«'+c+'»' for c in empty_cols)}: неясно, значение "
                             f"не применяется или не заполнено."),
                    fix="Заполнить значение или явно указать «не применяется» с причиной."))
                continue
        for m in PLACEHOLDER_INLINE.finditer(u.text):
            issues.append(_issue(
                scope="requirement", criterion="complete", severity="major",
                unit_ids=[u.id], quotes=[m.group(0).strip()], source="rule:placeholder",
                problem=f"Значение «{m.group(1).strip()}» не заполнено (стоит прочерк).",
                fix="Указать значение или зафиксировать, когда и кем оно будет определено."))
        m = TBD_RE.search(u.text)
        if m:
            issues.append(_issue(
                scope="requirement", criterion="complete", severity="major",
                unit_ids=[u.id], quotes=[_sentence_with(u.text, m.group(0))], source="rule:tbd",
                problem="Раздел или значение отложены на потом (TBD): содержание отсутствует.",
                fix="Заполнить содержание до передачи документа в разработку."))

    # 3. Незаполненный шаблон (варианты «Да / Нет» не выбраны) и пустые таблицы
    for t in doc.tables:
        unchosen = [(ln, cells) for ln, cells in t.rows
                    if any(TEMPLATE_CHOICE.match(c.strip()) for c in cells)]
        if unchosen:
            ln, cells = unchosen[0]
            issues.append(_issue(
                scope="set", criterion="complete", severity="major",
                unit_ids=_units_on_lines(doc, [ln]), quotes=[" | ".join(c for c in cells if c)],
                lines=[ln], source="rule:template-unfilled",
                problem=f"Таблица «{t.section.split(' › ')[-1]}» не заполнена: в {len(unchosen)} из "
                        f"{len(t.rows)} строк варианты «Да / Нет» не выбраны, ревью фактически не проводилось.",
                fix="Пройти чек-лист и проставить отметки с примечаниями."))
        if t.rows and all(not any(c.strip() for c in cells) for _, cells in t.rows):
            hdr = " | ".join(t.header)
            issues.append(_issue(
                scope="set", criterion="traceable", severity="major",
                unit_ids=[], quotes=[hdr] if hdr else [], lines=[t.line_start],
                source="rule:empty-table",
                problem=f"Таблица «{t.section.split(' › ')[-1]}» пустая: нет ни одной заполненной строки.",
                fix="Заполнить таблицу (ответственные, согласования) до утверждения документа."))

    # 4. Пустые разделы
    for k, h in enumerate(doc.headings):
        nxt = doc.headings[k + 1] if k + 1 < len(doc.headings) else None
        if nxt and nxt.level > h.level:
            continue  # у раздела есть подразделы
        end = nxt.line - 1 if nxt else len(doc.lines)
        body = [ln for ln in doc.lines[h.line:end] if ln.strip() and not re.match(r"^\s*-{3,}\s*$", ln)]
        if not body:
            issues.append(_issue(
                scope="set", criterion="complete", severity="major", unit_ids=[],
                quotes=[h.title], lines=[h.line], source="rule:empty-section",
                problem=f"Раздел «{h.title}» пустой.",
                fix="Заполнить раздел или удалить его с пояснением, почему он не применяется."))

    # 5. Версия и дата документа
    text = doc.text
    has_version = re.search(r"(верси[яи]|version|редакци[яи])\s*[:№]?\s*v?\d", text, re.IGNORECASE)
    has_date = re.search(r"\b\d{1,2}[./]\d{1,2}[./]\d{2,4}\b|\b\d{4}-\d{2}-\d{2}\b", text)
    if not has_version and not has_date:
        ln = _first_line(doc, r"верси") or 1
        issues.append(_issue(
            scope="set", criterion="modifiable", severity="major",
            unit_ids=_units_on_lines(doc, [ln]), quotes=[doc.lines[ln - 1].strip()], lines=[ln],
            source="rule:no-version",
            problem="У документа нет номера версии и даты: невозможно понять, какая редакция проверялась и "
                    "согласовывалась.",
            fix="Добавить версию, дату и историю изменений."))

    # 6. Разные единицы денежных сумм в одном документе
    minor_unit = _first_line(doc, r"тиын|копе[её]к|cents?\b")
    major_unit = _first_line(doc, r"тенге|₸|рубл|\bKZT\b")
    if minor_unit and major_unit:
        q1 = _fragment(doc.lines[minor_unit - 1], r"тиын\w*|копе\w*|cents?")
        if re.search(r"тенге|₸|рубл|KZT", q1):
            major_unit, q2 = minor_unit, None
        else:
            q2 = _fragment(doc.lines[major_unit - 1], r"тенге|₸|рубл\w*|KZT")
        issues.append(_issue(
            scope="set", criterion="consistent", severity="major",
            unit_ids=_units_on_lines(doc, sorted({minor_unit, major_unit})), quotes=[q for q in (q1, q2) if q],
            lines=sorted({minor_unit, major_unit}), source="rule:mixed-units",
            problem="Денежные суммы описаны в разных единицах (основная и дробная валюта). Без явного "
                    "правила пересчёта и округления сравнение суммы с порогом неоднозначно.",
            fix="Выбрать одну единицу хранения и сравнения либо описать правило пересчёта."))

    # 7. HTTP-коды: упомянуты, но не описаны
    described = set()
    for ln in doc.lines:
        m = re.match(r"^\s*(?:#{1,6}\s*|\*\*)\s*([1-5]\d\d)\b", ln)
        if m:
            described.add(m.group(1))
    if described:
        for idx, ln in enumerate(doc.lines, 1):
            if not re.search(r"результат|статус|код|http|ответ", ln, re.IGNORECASE):
                continue
            if re.match(r"^\s*(?:#{1,6}\s*|\*\*)\s*[1-5]\d\d\b", ln):
                continue
            for code in re.findall(r"(?<!\d)(?<!\d[\s ])\b([1-5]\d\d)\b(?![\s ]?\d)(?!\s*(?:₸|тенге|тиын))", ln):
                if code not in described:
                    issues.append(_issue(
                        scope="requirement", criterion="complete", severity="major",
                        unit_ids=_units_on_lines(doc, [idx]), quotes=[_sentence_with(ln, code)],
                        lines=[idx], source="rule:http-status",
                        problem=f"Код ответа {code} упомянут, но нигде не описан (нет условий и примера ответа).",
                        fix=f"Описать, когда возвращается {code}, и привести пример ответа — или убрать упоминание."))

    # 8. GET для операции изменения данных
    for t in doc.tables:
        joined = " ".join(" ".join(c) for _, c in t.rows)
        if re.search(r"\bGET\b", joined) and WRITE_WORDS.search(joined):
            ln = next((l for l, c in t.rows if any(re.fullmatch(r"GET", x.strip()) for x in c)), None) \
                or next(l for l, c in t.rows if re.search(r"\bGET\b", " ".join(c)))
            cells = dict(t.rows)[ln]
            issues.append(_issue(
                scope="requirement", criterion="correct", severity="major",
                unit_ids=_units_on_lines(doc, [ln]), quotes=[" | ".join(c for c in cells if c)],
                lines=[ln], source="rule:http-method",
                problem="Операция изменяет данные (сохранение/создание), но описана методом GET. GET должен быть "
                        "безопасным и идемпотентным: параметры попадают в логи и кэш прокси.",
                fix="Использовать POST/PUT/PATCH с телом запроса."))
    return issues


# ---------------------------------------------------------------- helpers

def _sentence_with(text: str, needle: str) -> str:
    for s in re.split(r"(?<=[.!?])\s+", text):
        if needle.lower() in s.lower():
            return s.strip()
    return text.strip()[:200]


def _fragment(line: str, pattern: str) -> str:
    clean = re.sub(r"[*`]", "", line).strip().strip("|").strip()
    for part in re.split(r"\s*\|\s*|(?<=[.!?])\s+", clean):
        if re.search(pattern, part, re.IGNORECASE):
            return part.strip()
    return clean[:160]


def _first_line(doc: Document, pattern: str) -> int | None:
    for k, ln in enumerate(doc.lines, 1):
        if re.search(pattern, ln, re.IGNORECASE):
            return k
    return None


def _units_on_lines(doc: Document, lines: list[int]) -> list[str]:
    out = []
    for ln in lines:
        for u in doc.units:
            if u.line_start <= ln <= u.line_end and u.id not in out:
                out.append(u.id)
    return out
