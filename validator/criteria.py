"""Критерии качества по ISO/IEC/IEEE 29148:2018 (п. 5.2.5, 5.2.6) и IEEE Std 830-1998 (п. 4.3)."""

# Свойства отдельного требования — ISO/IEC/IEEE 29148:2018, п. 5.2.5
REQ_CRITERIA = [
    {
        "key": "necessary", "name": "Необходимость", "short": "Необх.",
        "ref": "29148 п. 5.2.5",
        "desc": "Требование действительно нужно: без него теряется возможность или свойство системы; "
                "оно не дублирует другое требование и связано с целью документа.",
    },
    {
        "key": "appropriate", "name": "Уместность (нет лишних проектных решений)", "short": "Уместн.",
        "ref": "29148 п. 5.2.5",
        "desc": "Детализация соответствует уровню документа: требование говорит «что» нужно, а не «как» "
                "реализовать; нет навязанных технических решений без обоснования.",
    },
    {
        "key": "unambiguous", "name": "Однозначность", "short": "Однозн.",
        "ref": "29148 п. 5.2.5; IEEE 830 п. 4.3.2",
        "desc": "Допускает только одно толкование: нет расплывчатых слов, неопределённых терминов, "
                "неясных ссылок, двусмысленных условий и единиц измерения.",
    },
    {
        "key": "complete", "name": "Полнота", "short": "Полн.",
        "ref": "29148 п. 5.2.5; IEEE 830 п. 4.3.3",
        "desc": "Содержит всё нужное для реализации и проверки: условия, границы, единицы, "
                "поведение при ошибках и исключениях; нет пустых полей и TBD.",
    },
    {
        "key": "singular", "name": "Единичность (атомарность)", "short": "Един.",
        "ref": "29148 п. 5.2.5",
        "desc": "Описывает одну возможность или характеристику; не склеивает несколько независимых "
                "обязательств в одном пункте.",
    },
    {
        "key": "feasible", "name": "Реализуемость", "short": "Реализ.",
        "ref": "29148 п. 5.2.5",
        "desc": "Может быть выполнено при разумных технических, временных и бюджетных ограничениях.",
    },
    {
        "key": "verifiable", "name": "Проверяемость", "short": "Провер.",
        "ref": "29148 п. 5.2.5; IEEE 830 п. 4.3.6",
        "desc": "Выполнение можно объективно доказать тестом, анализом или инспекцией: есть измеримый "
                "критерий, условия и точка измерения.",
    },
    {
        "key": "correct", "name": "Корректность", "short": "Корр.",
        "ref": "29148 п. 5.2.5; IEEE 830 п. 4.3.1",
        "desc": "Точно отражает потребность и факты; не противоречит другим частям документа, примерам "
                "и критериям приёмки.",
    },
    {
        "key": "conforming", "name": "Соответствие шаблону и стилю", "short": "Соотв.",
        "ref": "29148 п. 5.2.5",
        "desc": "Оформлено по принятому шаблону, уникально идентифицировано, использует единый словарь "
                "терминов и форматов.",
    },
]

# Свойства набора требований — ISO/IEC/IEEE 29148:2018, п. 5.2.6, и спецификации — IEEE 830, п. 4.3
SET_CRITERIA = [
    {
        "key": "complete", "name": "Полнота набора",
        "ref": "29148 п. 5.2.6; IEEE 830 п. 4.3.3",
        "desc": "Набор покрывает все нужные функции, данные, интерфейсы, ограничения, ошибки и "
                "граничные случаи; нет пустых разделов и незаполненных шаблонов; границы охвата ясны.",
    },
    {
        "key": "consistent", "name": "Согласованность (непротиворечивость)",
        "ref": "29148 п. 5.2.6; IEEE 830 п. 4.3.4",
        "desc": "Требования не противоречат друг другу, примерам и критериям приёмки; одни и те же "
                "понятия, единицы и типы данных используются одинаково.",
    },
    {
        "key": "feasible", "name": "Реализуемость набора",
        "ref": "29148 п. 5.2.6",
        "desc": "Весь набор можно реализовать вместе в рамках ограничений проекта.",
    },
    {
        "key": "comprehensible", "name": "Понятность",
        "ref": "29148 п. 5.2.6",
        "desc": "Из набора понятно, что ожидается от системы и как требования связаны между собой.",
    },
    {
        "key": "validatable", "name": "Возможность валидации",
        "ref": "29148 п. 5.2.6",
        "desc": "По набору можно убедиться, что система решает исходную бизнес-цель; критерии приёмки "
                "покрывают требования.",
    },
    {
        "key": "ranked", "name": "Ранжированность по важности и стабильности",
        "ref": "IEEE 830 п. 4.3.5",
        "desc": "Для требований указан приоритет или стабильность.",
    },
    {
        "key": "modifiable", "name": "Модифицируемость",
        "ref": "IEEE 830 п. 4.3.7",
        "desc": "Документ структурирован, версионирован, без дублирования; изменения можно вносить "
                "безопасно.",
    },
    {
        "key": "traceable", "name": "Трассируемость",
        "ref": "IEEE 830 п. 4.3.8",
        "desc": "У требований есть уникальные идентификаторы, видна связь с целями, источниками и "
                "критериями приёмки, а также со смежными документами.",
    },
]

REQ_KEYS = [c["key"] for c in REQ_CRITERIA]
SET_KEYS = [c["key"] for c in SET_CRITERIA]
REQ_BY_KEY = {c["key"]: c for c in REQ_CRITERIA}
SET_BY_KEY = {c["key"]: c for c in SET_CRITERIA}

SEVERITIES = {
    "critical": "Критично",
    "major": "Существенно",
    "minor": "Незначительно",
}
SEVERITY_ORDER = {"critical": 0, "major": 1, "minor": 2}

# Порядок, в котором дефекты стоит исправлять (при равной серьёзности)
FIX_PRIORITY = ["consistent", "correct", "verifiable", "complete", "unambiguous", "feasible",
                "singular", "appropriate", "validatable", "traceable", "comprehensible",
                "modifiable", "necessary", "conforming", "ranked"]

_ALIASES = {
    "непротиворечив": "consistent", "согласован": "consistent", "противореч": "consistent",
    "consisten": "consistent", "однознач": "unambiguous", "ambig": "unambiguous",
    "полнот": "complete", "complet": "complete", "проверяем": "verifiable", "verif": "verifiable",
    "testab": "verifiable", "атомар": "singular", "единич": "singular", "singul": "singular",
    "atomic": "singular", "реализуем": "feasible", "feasib": "feasible", "корректн": "correct",
    "correct": "correct", "необходим": "necessary", "necess": "necessary", "уместн": "appropriate",
    "appropr": "appropriate", "implementation": "appropriate", "проектн": "appropriate",
    "соответств": "conforming", "conform": "conforming", "понятн": "comprehensible",
    "comprehens": "comprehensible", "валидац": "validatable", "valid": "validatable",
    "ранжир": "ranked", "rank": "ranked", "приорит": "ranked", "модифиц": "modifiable",
    "modif": "modifiable", "трассир": "traceable", "trace": "traceable",
}


def normalize_criterion(value: str, allowed: list) -> str:
    v = (value or "").strip().lower()
    if v in allowed:
        return v
    for frag, key in _ALIASES.items():
        if frag in v and key in allowed:
            return key
    return allowed[0] if "complete" not in allowed else "complete"


def normalize_severity(value: str) -> str:
    v = (value or "").strip().lower()
    if v in SEVERITIES:
        return v
    if any(s in v for s in ("crit", "крит", "block", "блок", "high", "высок")):
        return "critical"
    if any(s in v for s in ("minor", "low", "низ", "незнач", "мелк")):
        return "minor"
    return "major"


def criterion_name(key: str, scope: str = "requirement") -> str:
    table = REQ_BY_KEY if scope == "requirement" else SET_BY_KEY
    if key in table:
        return table[key]["name"]
    other = SET_BY_KEY if scope == "requirement" else REQ_BY_KEY
    return other.get(key, {"name": key})["name"]
