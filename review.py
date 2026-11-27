"""Проверки с помощью LLM: каждое требование (пачками) и набор целиком."""
from __future__ import annotations

from .criteria import REQ_KEYS, SET_KEYS, normalize_criterion, normalize_severity
from .llm import LLMClient, LLMError, LLMFatalError
from .models import Document, Issue
from . import prompts


def _as_list(x):
    if x is None:
        return []
    return x if isinstance(x, list) else [x]


def check_requirements(doc: Document, llm: LLMClient, batch_size: int = 8, log=print):
    """Возвращает (assessments, issues, errors).

    assessments: {unit_id: {"is_requirement": bool, "summary": str}} — для проверенных фрагментов.
    """
    units = [u for u in doc.units if u.checkable]
    assessments, issues, errors = {}, [], []
    batches = [units[i:i + batch_size] for i in range(0, len(units), batch_size)]
    for n, batch in enumerate(batches, 1):
        ids = [u.id for u in batch]
        log(f"[LLM] проверка требований: пачка {n}/{len(batches)} ({ids[0]}…{ids[-1]})")
        try:
            data = llm.complete_json(prompts.SYSTEM, prompts.requirement_prompt(doc.lines, batch))
        except LLMFatalError:
            raise
        except LLMError as e:
            errors.append(f"Пачка {ids[0]}…{ids[-1]}: {e}")
            log(f"  ошибка: {e}")
            continue
        items = {str(it.get("id", "")).strip(): it for it in _as_list(data.get("items"))
                 if isinstance(it, dict)}
        for u in batch:
            it = items.get(u.id)
            if it is None:
                errors.append(f"{u.id}: модель не вернула оценку")
                continue
            assessments[u.id] = {
                "is_requirement": bool(it.get("is_requirement", True)),
                "summary": str(it.get("summary") or "").strip(),
            }
            for raw in _as_list(it.get("issues")):
                if not isinstance(raw, dict):
                    continue
                issues.append(Issue(
                    scope="requirement",
                    criterion=normalize_criterion(str(raw.get("criterion", "")), REQ_KEYS),
                    severity=normalize_severity(str(raw.get("severity", ""))),
                    problem=str(raw.get("problem") or "").strip(),
                    fix=str(raw.get("fix") or "").strip(),
                    unit_ids=[u.id],
                    quotes=[str(q) for q in _as_list(raw.get("quote") or raw.get("quotes")) if q],
                    source="llm"))
    return assessments, issues, errors


def check_set(doc: Document, llm: LLMClient, log=print):
    """Возвращает (criteria_status, issues, overall, errors)."""
    units = [u for u in doc.units if u.checkable]
    criteria, issues, overall, errors = {}, [], "", []
    for name, builder in (("согласованность", prompts.consistency_prompt),
                          ("полнота и структура", prompts.completeness_prompt)):
        log(f"[LLM] проверка набора: {name}")
        try:
            data = llm.complete_json(prompts.SYSTEM, builder(doc.lines, units))
        except LLMFatalError:
            raise
        except LLMError as e:
            errors.append(f"Проверка набора ({name}): {e}")
            log(f"  ошибка: {e}")
            continue
        for k, v in (data.get("criteria") or {}).items():
            key = normalize_criterion(k, SET_KEYS)
            if isinstance(v, dict):
                status = str(v.get("status", "")).lower()
                criteria[key] = {"status": status if status in ("ok", "partial", "violation") else "partial",
                                 "comment": str(v.get("comment") or "").strip()}
        for raw in _as_list(data.get("issues")):
            if not isinstance(raw, dict):
                continue
            issues.append(Issue(
                scope="set",
                criterion=normalize_criterion(str(raw.get("criterion", "")), SET_KEYS),
                severity=normalize_severity(str(raw.get("severity", ""))),
                problem=str(raw.get("problem") or "").strip(),
                fix=str(raw.get("fix") or "").strip(),
                unit_ids=[str(x).strip() for x in _as_list(raw.get("related"))],
                quotes=[str(q) for q in _as_list(raw.get("quotes") or raw.get("quote")) if q],
                source="llm"))
        if data.get("overall"):
            overall = (overall + " " + str(data["overall"]).strip()).strip()
    return criteria, issues, overall, errors
