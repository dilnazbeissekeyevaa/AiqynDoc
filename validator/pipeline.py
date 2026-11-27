"""Конвейер проверки: общий для командной строки (cli.py) и сайта (web.py)."""
from __future__ import annotations

import hashlib
import json
import os
import subprocess
import time
from datetime import datetime
from pathlib import Path

from . import __version__
from .criteria import REQ_CRITERIA, SET_CRITERIA
from .ingest import IngestError, load_document
from .llm import LLMError, LLMFatalError, client_from_env
from .report import render
from .review import check_requirements, check_set
from .rules import run_rules
from .segment import segment
from .verify import QuoteIndex, norm, verify_issues

ROOT = Path(__file__).resolve().parent.parent


class PipelineError(Exception):
    def __init__(self, message: str, code: int = 1):
        super().__init__(message)
        self.code = code


def load_env(path: Path) -> None:
    """Мини-загрузчик .env: KEY=VALUE, без перезаписи уже заданных переменных."""
    if not path.exists():
        return
    for line in path.read_text(encoding="utf-8-sig").splitlines():
        line = line.strip()
        if not line or line.startswith("#") or "=" not in line:
            continue
        k, v = line.split("=", 1)
        k, v = k.strip(), v.split(" #", 1)[0].strip().strip('"').strip("'")
        if k and k not in os.environ:
            os.environ[k] = v


def agent_version() -> str:
    try:
        run = lambda *a: subprocess.run(["git", "-C", str(ROOT), *a], capture_output=True,
                                        text=True, timeout=5).stdout.strip()
        sha = run("rev-parse", "--short", "HEAD")
        if not sha:
            return f"v{__version__} (вне git)"
        tag = run("describe", "--tags", "--exact-match")
        dirty = run("status", "--porcelain", "--untracked-files=no")
        label = f"v{__version__}, коммит {sha}" + (f", тег {tag}" if tag else "")
        return label + (" (есть незакоммиченные изменения)" if dirty else "")
    except Exception:
        return f"v{__version__}"


def dedupe(issues):
    out, seen = [], []
    for it in issues:
        q = norm(it.quotes[0]) if it.quotes else ""
        dup = any(s_scope == it.scope and s_crit == it.criterion
                  and set(s_units) & set(it.unit_ids or ["-"]) and q and s_q and (q in s_q or s_q in q)
                  for s_scope, s_crit, s_units, s_q in seen)
        if not dup:
            seen.append((it.scope, it.criterion, it.unit_ids or ["-"], q))
            out.append(it)
    return out


def run_pipeline(input_path: str, output_path: str = "reports/report.md", *, provider=None, model=None,
                 offline=False, batch_size=8, min_interval=0.0, no_cache=False, json_path=None,
                 display_name=None, log=print) -> dict:
    """Прогоняет проверку, пишет отчёт .md и данные .json. Возвращает данные отчёта."""
    t0 = time.time()
    try:
        md, fmt = load_document(input_path)
    except IngestError as e:
        raise PipelineError(f"Ошибка чтения: {e}", 2)
    doc = segment(md, path=display_name or input_path, fmt=fmt)
    log(f"Документ «{doc.title}»: {len(doc.units)} фрагментов, {sum(u.checkable for u in doc.units)} к проверке")

    issues = run_rules(doc)
    log(f"Правила: {len(issues)} замечаний")

    assessments, set_criteria, overall, errors, llm_issues = {}, {}, "", [], []
    llm = None
    if not offline:
        try:
            llm = client_from_env(provider, model, min_interval=min_interval,
                                  cache_dir=None if no_cache else str(ROOT / ".cache" / "llm"), log=log)
        except LLMError as e:
            raise PipelineError(f"Ошибка настройки модели: {e}", 3)
        log(f"Модель: {llm.label}")
        try:
            assessments, req_issues, e1 = check_requirements(doc, llm, batch_size=batch_size, log=log)
            set_criteria, set_issues, overall, e2 = check_set(doc, llm, log=log)
        except LLMFatalError as e:
            raise PipelineError(f"Остановлено: {e}", 3)
        errors += e1 + e2
        llm_issues = req_issues + set_issues
        if not assessments and not set_criteria:
            raise PipelineError("Модель не ответила ни на один запрос — отчёт не сформирован. "
                                "Проверьте ключ и сеть или запустите без ИИ (--offline).\n" +
                                "\n".join(errors[:3]), 4)

    index = QuoteIndex(doc.lines)
    kept, dropped = verify_issues(llm_issues, index, {u.id for u in doc.units})
    for it in issues:   # у правил цитаты взяты из документа; уточняем номера строк
        found = [index.locate(q) for q in it.quotes]
        if any(found):
            it.lines = sorted({ln for ln in found if ln} | set(it.lines))
        elif not it.lines:
            it.lines = sorted({u.line_start for u in doc.units if u.id in it.unit_ids})
    all_issues = dedupe(issues + kept)
    if not offline:
        log(f"Проверка цитат: подтверждено {len(kept)}, отброшено {len(dropped)}")

    raw = Path(input_path).read_bytes()
    passport = {
        "Документ": doc.title,
        "Файл": f"{display_name or input_path} ({fmt}, SHA-256 {hashlib.sha256(raw).hexdigest()[:16]}…)",
        "Дата прогона": datetime.now().astimezone().strftime("%Y-%m-%d %H:%M:%S %Z"),
        "Модель": llm.label if llm else "не использовалась (только правила)",
        "Версия агента": agent_version(),
        "Критерии": "ISO/IEC/IEEE 29148:2018 п. 5.2.5, 5.2.6; IEEE Std 830-1998 п. 4.3",
        "Длительность": f"{time.time() - t0:.0f} с",
    }
    if llm:
        s = llm.stats
        passport["Запросов к модели"] = (f"{s['calls']} (из кэша: {s['cached']}, повторов: {s['retries']}; "
                                         f"токенов вход/выход: {s['input_tokens']}/{s['output_tokens']})")
        passport["Температура"] = str(llm.temperature)

    ctx = {"doc": doc, "passport": passport, "issues": all_issues, "assessments": assessments,
           "set_criteria": set_criteria, "overall": overall, "errors": errors,
           "dropped": len(dropped), "offline": offline}
    report_md = render(ctx)   # заодно проставляет коды D-/S- и считает итоговые статусы (ctx["computed"])

    out = Path(output_path)
    out.parent.mkdir(parents=True, exist_ok=True)
    out.write_text(report_md, encoding="utf-8")
    data = {
        "passport": passport,
        "offline": offline,
        "document": {"title": doc.title, "format": fmt, "lines": doc.lines},
        "criteria": {"requirement": REQ_CRITERIA, "set": SET_CRITERIA},
        "units": [{"id": u.id, "src_id": u.src_id, "section": u.section, "kind": u.kind,
                   "checkable": u.checkable, "lines": [u.line_start, u.line_end], "text": u.text,
                   "assessed": u.id in assessments, **assessments.get(u.id, {})} for u in doc.units],
        "issues": [{"code": getattr(i, "code", ""), **i.to_dict()} for i in all_issues],
        "set_criteria": ctx["computed"]["set_status"],
        "summary": ctx["computed"]["summary"],
        "overall": overall,
        "dropped_unverified": [i.to_dict() for i in dropped],
        "errors": errors,
        "report_md": str(out),
    }
    jp = Path(json_path) if json_path else out.with_suffix(".json")
    jp.write_text(json.dumps(data, ensure_ascii=False, indent=2), encoding="utf-8")
    data["report_json"] = str(jp)
    log(f"Готово: отчёт {out}, данные {jp}")
    return data
