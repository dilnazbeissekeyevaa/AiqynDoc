"""Точка входа: python -m validator <файл требований> -o <файл отчёта>."""
from __future__ import annotations

import argparse
import os
import sys
from pathlib import Path

from .pipeline import ROOT, PipelineError, load_env, run_pipeline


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
    ap.add_argument("--min-interval", type=float, default=None,
                    help="минимальная пауза между запросами, сек (для бесплатных лимитов)")
    ap.add_argument("--offline", action="store_true", help="без модели: только детерминированные правила")
    ap.add_argument("--no-cache", action="store_true", help="не использовать кэш ответов модели")
    ap.add_argument("--env", default=str(ROOT / ".env"), help="путь к .env")
    args = ap.parse_args(argv)

    load_env(Path(args.env))
    load_env(Path.cwd() / ".env")
    min_interval = args.min_interval if args.min_interval is not None else \
        float(os.getenv("LLM_MIN_INTERVAL", "0") or 0)
    log = lambda m: print(m, file=sys.stderr, flush=True)
    try:
        run_pipeline(args.input, args.output, provider=args.provider, model=args.model, offline=args.offline,
                     batch_size=args.batch_size, min_interval=min_interval, no_cache=args.no_cache,
                     json_path=args.json, log=log)
    except PipelineError as e:
        log(str(e))
        return e.code
    return 0
