"""Сборка отчёта (Markdown) из результатов проверки."""
from __future__ import annotations

from collections import Counter

from .criteria import (REQ_CRITERIA, SET_CRITERIA, SEVERITIES, SEVERITY_ORDER, FIX_PRIORITY,
                       criterion_name)

ICON = {"critical": "❌", "major": "❌", "minor": "⚠️"}
SEV_ICON = {"critical": "🔴", "major": "🟠", "minor": "🟡"}
STATUS = {"ok": "✅ соответствует", "partial": "⚠️ частично", "violation": "❌ нарушено",
          None: "· не оценивалось"}


def esc(s: str, limit: int | None = None) -> str:
    s = (s or "").replace("\n", " ").replace("|", "\\|").strip()
    if limit and len(s) > limit:
        s = s[:limit - 1].rstrip() + "…"
    return s


def quote_md(s: str, limit: int = 600) -> str:
    s = s.strip()
    if len(s) > limit:
        s = s[:limit - 1] + "…"
    return "\n".join("> " + ln for ln in s.splitlines() or [""])


def _sort_key(it):
    pr = FIX_PRIORITY.index(it.criterion) if it.criterion in FIX_PRIORITY else 99
    return (SEVERITY_ORDER.get(it.severity, 9), pr, it.lines[0] if it.lines else 10 ** 6)


def _loc(it) -> str:
    lines = sorted(set(it.lines))
    return ("стр. " + ", ".join(map(str, lines))) if lines else ""


def render(ctx: dict) -> str:
    doc = ctx["doc"]
    units = doc.units
    checkable = [u for u in units if u.checkable]
    issues = sorted(ctx["issues"], key=_sort_key)
    req_issues = [i for i in issues if i.scope == "requirement"]
    set_issues = [i for i in issues if i.scope == "set"]
    for k, it in enumerate(req_issues, 1):
        it.code = f"D-{k:03d}"
    for k, it in enumerate(set_issues, 1):
        it.code = f"S-{k:02d}"
    assess = ctx.get("assessments", {})
    by_unit: dict[str, list] = {}
    for it in req_issues:
        for uid in it.unit_ids:
            by_unit.setdefault(uid, []).append(it)
    set_refs: dict[str, list] = {}
    for it in set_issues:
        for uid in it.unit_ids:
            set_refs.setdefault(uid, []).append(it.code)

    out: list[str] = []
    w = out.append
    p = ctx["passport"]

    w(f"# Отчёт о проверке требований: «{doc.title}»\n")
    if ctx.get("offline"):
        w("> ⚠️ Прогон выполнен в режиме `--offline`: работали только детерминированные правила, модель не "
          "вызывалась. Для полной проверки запустите агента с ключом LLM.\n")
    if ctx.get("errors"):
        w("> ⚠️ Часть проверок модели завершилась ошибкой — см. раздел «Журнал прогона».\n")

    # ---------------------------------------------------------------- 1. Паспорт
    w("## 1. Паспорт прогона\n")
    w("| Параметр | Значение |\n| :--- | :--- |")
    for k, v in p.items():
        w(f"| {esc(k)} | {esc(str(v))} |")
    w("")

    # ---------------------------------------------------------------- 2. Нарезка
    w("## 2. Как агент нарезал требования\n")
    w(f"Документ разбит на **{len(units)}** фрагментов по структуре разметки: пункты списков, абзацы, строки "
      f"таблиц, блоки кода. Если у фрагмента в документе нет своего номера, агент присвоил идентификатор "
      f"`R-NNN` и сохранил цитату. Проверено по критериям: **{len(checkable)}**. "
      f"Служебные разделы (чек-лист ревью, согласования) — **{len(units) - len(checkable)}**: они не "
      f"оцениваются как требования, но учитываются при проверке набора.\n")
    w("| ID в отчёте | ID в документе | Раздел | Строки | Краткая формулировка | Цитата |")
    w("| :--- | :--- | :--- | :--- | :--- | :--- |")
    for u in units:
        a = assess.get(u.id, {})
        summary = a.get("summary") or ""
        if not u.checkable:
            summary = "служебный фрагмент (не оценивается)"
        elif a and not a.get("is_requirement", True):
            summary = ("описательный фрагмент: " + summary) if summary else "описательный фрагмент"
        sec = " › ".join(u.section.split(" › ")[-2:])
        w(f"| {u.id} | {esc(u.src_id)} | {esc(sec, 60)} | {u.lines_label()} | {esc(summary, 120)} | "
          f"«{esc(u.text, 110)}» |")
    w("")

    # ---------------------------------------------------------------- 3. Каждое требование
    w("## 3. Проверка каждого требования\n")
    w("Критерии: ISO/IEC/IEEE 29148:2018, п. 5.2.5; IEEE 830-1998, п. 4.3. Обозначения: ✅ — соответствует, "
      "❌ — нарушение (критичное или существенное), ⚠️ — незначительное замечание, · — не оценивалось.\n")
    w("### 3.1. Матрица соответствия\n")
    w("| ID | ID в док. | " + " | ".join(c["short"] for c in REQ_CRITERIA) + " | Замечаний |")
    w("| :--- | :--- | " + " | ".join(":---:" for _ in REQ_CRITERIA) + " | :---: |")
    for u in checkable:
        its = by_unit.get(u.id, [])
        cells = []
        for c in REQ_CRITERIA:
            hit = [i for i in its if i.criterion == c["key"]]
            if hit:
                worst = min(hit, key=lambda i: SEVERITY_ORDER[i.severity])
                cells.append(ICON[worst.severity])
            elif u.id in assess:
                cells.append("✅")
            else:
                cells.append("·")
        w(f"| {u.id} | {esc(u.src_id, 30)} | " + " | ".join(cells) + f" | {len(its) or '—'} |")
    w("")

    w("### 3.2. Замечания по требованиям\n")
    any_detail = False
    for u in checkable:
        its = sorted(by_unit.get(u.id, []), key=_sort_key)
        if not its:
            continue
        any_detail = True
        w(f"#### {u.id} · {u.src_id} (строки {u.lines_label()})\n")
        w(f"*Раздел:* {u.section}\n")
        w(quote_md(u.text) + "\n")
        for it in its:
            w(f"- {SEV_ICON[it.severity]} **{it.code} · {criterion_name(it.criterion)} · "
              f"{SEVERITIES[it.severity]}** ({_loc(it)}; источник: {_src(it)})  ")
            w(f"  Цитата: «{esc(it.quotes[0], 300)}»  ")
            w(f"  Проблема: {esc(it.problem)}  ")
            if it.fix:
                w(f"  Как исправить: {esc(it.fix)}")
        if set_refs.get(u.id):
            w(f"\n*Также участвует в замечаниях к набору:* {', '.join(sorted(set(set_refs[u.id])))}")
        w("")
    if not any_detail:
        w("Замечаний к отдельным требованиям нет.\n")
    clean = [u.id for u in checkable if u.id in assess and not by_unit.get(u.id)]
    if clean:
        w(f"Без замечаний по всем критериям: {', '.join(clean)}.\n")

    # ---------------------------------------------------------------- 4. Набор целиком
    w("## 4. Проверка всего набора требований\n")
    w("Критерии: ISO/IEC/IEEE 29148:2018, п. 5.2.6; IEEE 830-1998, п. 4.3.\n")
    w("| Критерий | Источник | Оценка | Комментарий | Замечания |")
    w("| :--- | :--- | :--- | :--- | :--- |")
    set_status = ctx.get("set_criteria", {})
    computed_set = {}
    for c in SET_CRITERIA:
        hits = [i for i in set_issues if i.criterion == c["key"]]
        st = set_status.get(c["key"], {})
        status = st.get("status")
        if hits:
            worst = min(hits, key=lambda i: SEVERITY_ORDER[i.severity]).severity
            computed = "violation" if worst in ("critical", "major") else "partial"
            status = computed if status in (None, "ok") or SEVERITY_ORDER[worst] < 2 else status
        computed_set[c["key"]] = {"status": status, "comment": st.get("comment", ""),
                                  "issues": [i.code for i in hits]}
        w(f"| {c['name']} | {c['ref']} | {STATUS.get(status, STATUS[None])} | {esc(st.get('comment', ''), 200)} | "
          f"{', '.join(i.code for i in hits) or '—'} |")
    w("")
    if ctx.get("overall"):
        w(f"**Общая оценка модели:** {ctx['overall']}\n")
    if set_issues:
        for it in set_issues:
            rel = ", ".join(it.unit_ids) if it.unit_ids else "—"
            w(f"- {SEV_ICON[it.severity]} **{it.code} · {criterion_name(it.criterion, 'set')} · "
              f"{SEVERITIES[it.severity]}** (связанные требования: {rel}; {_loc(it)}; источник: {_src(it)})  ")
            for q in it.quotes[:4]:
                w(f"  Цитата: «{esc(q, 300)}»  ")
            w(f"  Проблема: {esc(it.problem)}  ")
            if it.fix:
                w(f"  Как исправить: {esc(it.fix)}")
        w("")
    else:
        w("Замечаний к набору нет.\n")

    # ---------------------------------------------------------------- 5. Сводка
    w("## 5. Сводка\n")
    sev = Counter(i.severity for i in issues)
    reqs = [u for u in checkable if assess.get(u.id, {}).get("is_requirement", True)]
    with_issues = {uid for i in req_issues for uid in i.unit_ids}
    w("| Показатель | Значение |\n| :--- | :--- |")
    w(f"| Фрагментов в документе | {len(units)} |")
    w(f"| Проверено по критериям | {len(checkable)} (из них требований: {len(reqs)}) |")
    w(f"| Требований с замечаниями | {len(with_issues)} |")
    w(f"| Всего нарушений | {len(issues)} (к требованиям: {len(req_issues)}, к набору: {len(set_issues)}) |")
    w(f"| 🔴 Критичных | {sev.get('critical', 0)} |")
    w(f"| 🟠 Существенных | {sev.get('major', 0)} |")
    w(f"| 🟡 Незначительных | {sev.get('minor', 0)} |")
    if ctx.get("dropped"):
        w(f"| Отброшено замечаний модели без подтверждённой цитаты | {ctx['dropped']} |")
    w("")
    by_crit = Counter(i.criterion for i in req_issues)
    if by_crit:
        w("Нарушения отдельных требований по критериям: " + "; ".join(
            f"{criterion_name(k)} — {v}" for k, v in by_crit.most_common()) + ".\n")

    w("### Критичные дефекты\n")
    groups = [("Непроверяемые формулировки", {"verifiable"}),
              ("Противоречивые формулировки", {"consistent", "correct"}),
              ("Неполные формулировки", {"complete"}),
              ("Прочие критичные", None)]
    crit = [i for i in issues if i.severity == "critical"]
    pool = crit or [i for i in issues if i.severity == "major" and
                    i.criterion in ("verifiable", "consistent", "correct", "complete")]
    if not crit and pool:
        w("Критичных дефектов не выявлено; ниже — существенные дефекты этих типов.\n")
    used = set()
    for title, keys in groups:
        items = [i for i in pool if (keys is None or i.criterion in keys) and id(i) not in used]
        if not items:
            continue
        w(f"**{title}:**\n")
        for i in items:
            used.add(id(i))
            where = ", ".join(i.unit_ids) or _loc(i)
            w(f"- {i.code} ({where}): {esc(i.problem, 260)}")
        w("")
    if not pool:
        w("Не выявлено.\n")

    # ---------------------------------------------------------------- 6. Итог
    w("## 6. Итог\n")
    n_crit, n_major = sev.get("critical", 0), sev.get("major", 0)
    if n_crit:
        verdict = (f"**Нет, начинать разработку и тестирование по этому документу нельзя.** Найдено {n_crit} "
                   f"критичных дефектов: при текущих формулировках разработчики и тестировщики поймут "
                   f"требования по-разному, а часть критериев приёмки противоречит требованиям.")
    elif n_major:
        verdict = (f"**Условно: начинать можно только после уточнения {n_major} существенных замечаний** — "
                   f"иначе высок риск доработок.")
    else:
        verdict = "**Да, документ можно передавать в разработку и тестирование.**"
    if ctx.get("offline"):
        verdict += " (Оценка только по правилам, без модели — смысловые противоречия не проверялись.)"
    w(verdict + "\n")
    level = "block" if n_crit else ("warn" if n_major else "ok")
    w("**Что исправить в первую очередь:**\n")
    top, seen = [], set()
    for i in issues:
        key = (i.criterion, tuple(i.unit_ids))
        if key in seen:
            continue
        seen.add(key)
        top.append(i)
        if len(top) >= 7:
            break
    for k, i in enumerate(top, 1):
        where = ", ".join(i.unit_ids) or _loc(i)
        fix = i.fix or i.problem
        w(f"{k}. **{i.code}** ({where}, {criterion_name(i.criterion, i.scope)}): {esc(fix, 300)}")
    w("")
    ctx["computed"] = {
        "set_status": computed_set,
        "summary": {
            "verdict_level": level, "verdict_text": verdict.replace("**", ""),
            "units": len(units), "checked": len(checkable), "requirements": len(reqs),
            "with_issues": len(with_issues), "issues": len(issues), "req_issues": len(req_issues),
            "set_issues": len(set_issues), "critical": n_crit, "major": n_major,
            "minor": sev.get("minor", 0), "dropped": ctx.get("dropped", 0),
            "fix_first": [{"code": i.code, "where": ", ".join(i.unit_ids) or _loc(i),
                           "criterion": criterion_name(i.criterion, i.scope), "text": i.fix or i.problem,
                           "severity": i.severity} for i in top],
        },
    }

    # ---------------------------------------------------------------- Приложения
    w("## Приложение А. Методика\n")
    w("1. Документ читается и приводится к единой разметке (Markdown/PDF/DOCX).")
    w("2. Нарезка на фрагменты выполняется кодом по структуре документа — у каждого фрагмента стабильный ID и "
      "номера строк.")
    w("3. Детерминированные правила (без модели) ищут типовые дефекты: расплывчатые слова, прочерки и TBD, "
      "незаполненные шаблоны, пустые разделы и таблицы, отсутствие версии, смешение единиц, неописанные коды "
      "ответа, GET для изменения данных.")
    w("4. Модель проверяет каждый фрагмент по 9 критериям п. 5.2.5 с учётом всего документа, затем набор "
      "целиком — на согласованность и полноту (п. 5.2.6, IEEE 830 п. 4.3).")
    w("5. Каждая цитата из ответа модели ищется в исходном тексте. Замечания без подтверждённой цитаты "
      "отбрасываются — так в отчёт не попадают выдуманные дефекты.\n")
    if ctx.get("errors"):
        w("## Приложение Б. Журнал прогона\n")
        for e in ctx["errors"]:
            w(f"- {esc(e, 400)}")
        w("")
    return "\n".join(out)


def _src(it) -> str:
    if it.source.startswith("rule:"):
        return "правило " + it.source.split(":", 1)[1]
    return "модель"
