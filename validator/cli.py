"""Точка входа: python -m validator <файл требований> -o <файл отчёта>."""
from __future__ import annotations

import argparse
import hashlib
import json
import os
import subprocess
import sys
import time
from datetime import datetime
from pathlib import Path

from . import __version__
from .ingest import IngestError, load_document
from .llm import LLMError, LLMFatalError, client_from_env
from .review import check_requirements, check_set
from .rules import run_rules
from .segment import segment
from .verify import QuoteIndex, norm, verify_issues
from .report import render

ROOT = Path(__file__).resolve().parent.parent


def load_env(path: Path) -> None:
    """Мини-загрузчик .env: KEY=VALUE, без перезаписи уже заданных переменных."""
    if not path.exists():
        return
    for line in path.read_text(encoding="utf-8").splitlines():
        line = line.strip()
        if not line or line.startswith("#") or "=" not in line:
            continue
        k, v = line.split("=", 1)
        k, v = k.strip(), v.strip().strip('"').strip("'")
        if k and k not in os.environ:
            os.environ[k] = v


def agent_version() -> str:
    try:
        sha = subprocess.run(["git", "-C", str(ROOT), "rev-parse", "--short", "HEAD"],
                             capture_output=True, text=True, timeout=5).stdout.strip()
        if not sha:
            return f"v{__version__} (вне git)"
        tag = subprocess.run(["git", "-C", str(ROOT), "describe", "--tags", "--exact-match"],
                             capture_output=True, text=True, timeout=5).stdout.strip()
        dirty = subprocess.run(["git", "-C", str(ROOT), "status", "--porcelain", "--untracked-files=no"],
                               capture_output=True, text=True, timeout=5).stdout.strip()
        label = f"v{__version__}, коммит {sha}" + (f", тег {tag}" if tag else "")
        return label + (" (есть незакоммиченные изменения)" if dirty else "")
    except Exception:
        return f"v{__version__}"


def dedupe(issues):
    out, seen = [], []
    for it in issues:
        q = norm(it.quotes[0]) if it.quotes else ""
        dup = False
        for s_scope, s_crit, s_units, s_q in seen:
            if s_scope == it.scope and s_crit == it.criterion and set(s_units) & set(it.unit_ids or ["-"]) \
                    and q and s_q and (q in s_q or s_q in q):
                dup = True
                break
        if not dup:
            seen.append((it.scope, it.criterion, it.unit_ids or ["-"], q))
            out.append(it)
    return out


def main(argv=None) -> int:
    ap = argparse.ArgumentParser(
        prog="python -m validator",
        description="ИИ-агент статической проверки документа с требованиями (ISO/IEC/IEEE 29148, IEEE 830).")
    ap.add_argument("input", help="путь к документу требований (.md, .txt, .pdf, .docx)")
    ap.add_argument("-o", "--output", default="reports/report.md", help="путь к файлу отчёта (.md)")
    ap.add_argument("--json", help="дополнительно сохранить результаты в JSON (по умолчанию рядом с отчётом)")
    ap.add_argument("--provider", help="gemini | openai | anthropic | ollama (по умолчанию из .env)")
    ap.add_argument("--model", help="имя модели (по умолчанию из .env)")
    ap.add_argument("--batch-size", type=int, default=8, help="сколько требований в одном запросе к модели")
    ap.add_argument("--min-interval", type=float, default=float(os.getenv("LLM_MIN_INTERVAL", "0") or 0),
                    help="минимальная пауза между запросами, сек (для бесплатных лимитов)")
    ap.add_argument("--offline", action="store_true", help="без модели: только детерминированные правила")
    ap.add_argument("--no-cache", action="store_true", help="не использовать кэш ответов модели")
    ap.add_argument("--env", default=str(ROOT / ".env"), help="путь к .env")
    args = ap.parse_args(argv)

    load_env(Path(args.env))
    load_env(Path.cwd() / ".env")
    log = lambda m: print(m, file=sys.stderr, flush=True)
    t0 = time.time()

    try:
        md, fmt = load_document(args.input)
    except IngestError as e:
        log(f"Ошибка чтения: {e}")
        return 2
    doc = segment(md, path=args.input, fmt=fmt)
    log(f"Документ «{doc.title}»: {len(doc.units)} фрагментов, "
        f"{sum(u.checkable for u in doc.units)} к проверке")

    issues = run_rules(doc)
    log(f"Правила: {len(issues)} замечаний")

    assessments, set_criteria, overall, errors = {}, {}, "", []
    llm = None
    if not args.offline:
        try:
            llm = client_from_env(args.provider, args.model, min_interval=args.min_interval,
                                  cache_dir=None if args.no_cache else str(ROOT / ".cache" / "llm"), log=log)
        except LLMError as e:
            log(f"Ошибка настройки модели: {e}")
            return 3
        log(f"Модель: {llm.label}")
        try:
            assessments, req_issues, e1 = check_requirements(doc, llm, batch_size=args.batch_size, log=log)
            set_criteria, set_issues, overall, e2 = check_set(doc, llm, log=log)
        except LLMFatalError as e:
            log(f"Остановлено: {e}")
            return 3
        errors += e1 + e2
        llm_issues = req_issues + set_issues
        if not assessments and not set_criteria:
            log("Модель не ответила ни на один запрос — отчёт не сформирован. Проверьте ключ и сеть, "
                "или запустите с --offline.")
            for e in errors[:3]:
                log("  " + e)
            return 4
    else:
        llm_issues = []

    index = QuoteIndex(doc.lines)
    ids = {u.id for u in doc.units}
    kept, dropped = verify_issues(llm_issues, index, ids)
    # у правил цитаты взяты из документа; уточняем номера строк
    for it in issues:
        found = [index.locate(q) for q in it.quotes]
        if any(found):
            it.lines = sorted({ln for ln in found if ln} | set(it.lines))
        elif not it.lines:
            it.lines = sorted({u.line_start for u in doc.units if u.id in it.unit_ids})
    all_issues = dedupe(issues + kept)
    log(f"Модель: {len(kept)} замечаний подтверждено цитатами, {len(dropped)} отброшено")

    raw = Path(args.input).read_bytes()
    passport = {
        "Документ": doc.title,
        "Файл": f"{args.input} ({fmt}, SHA-256 {hashlib.sha256(raw).hexdigest()[:16]}…)",
        "Дата прогона": datetime.now().astimezone().strftime("%Y-%m-%d %H:%M:%S %Z"),
        "Модель": llm.label if llm else "не использовалась (--offline)",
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
           "dropped": len(dropped), "offline": args.offline}
    report = render(ctx)

    out = Path(args.output)
    out.parent.mkdir(parents=True, exist_ok=True)
    out.write_text(report, encoding="utf-8")
    json_path = Path(args.json) if args.json else out.with_suffix(".json")
    json_path.write_text(json.dumps({
        "passport": passport,
        "units": [{"id": u.id, "src_id": u.src_id, "section": u.section, "kind": u.kind,
                   "lines": [u.line_start, u.line_end], "text": u.text,
                   **assessments.get(u.id, {})} for u in doc.units],
        "issues": [{"code": getattr(i, "code", ""), **i.to_dict()} for i in all_issues],
        "set_criteria": set_criteria, "overall": overall,
        "dropped_unverified": [i.to_dict() for i in dropped], "errors": errors,
    }, ensure_ascii=False, indent=2), encoding="utf-8")
    log(f"Готово: отчёт {out}, данные {json_path}")
    return 0
