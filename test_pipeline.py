"""Тесты без реального ключа: правила, нарезка, проверка цитат и полный прогон через фейковый API Gemini.

Запуск: python -m unittest discover -s tests -v
"""
import json
import re
import sys
import tempfile
import threading
import unittest
from http.server import BaseHTTPRequestHandler, HTTPServer
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

from validator.cli import main                       # noqa: E402
from validator.llm import LLMClient                  # noqa: E402
from validator.rules import run_rules                # noqa: E402
from validator.segment import segment                # noqa: E402
from validator.verify import QuoteIndex              # noqa: E402

SAMPLE = ROOT / "tests" / "fixtures" / "sample.md"


def fake_model_answer(prompt: str) -> dict:
    """Имитирует ответ модели: одно реальное замечание и одно с выдуманной цитатой."""
    if '"items"' in prompt:
        frags = re.findall(r"^\[(R-\d+)\] \(.*?\)\n(.+)$", prompt, re.M)
        items = []
        for k, (rid, text) in enumerate(frags):
            issues = []
            if k == 0:
                words = " ".join(text.split()[:5])
                issues.append({"criterion": "singular", "severity": "major", "quote": words,
                               "problem": "Несколько обязательств в одном пункте.", "fix": "Разделить."})
                issues.append({"criterion": "verifiable", "severity": "critical",
                               "quote": "этой фразы в документе нет совсем",
                               "problem": "выдумка", "fix": "-"})
            items.append({"id": rid, "is_requirement": True, "summary": "тестовая суть", "issues": issues})
        return {"items": items}
    return {"criteria": {"consistent": {"status": "violation", "comment": "есть противоречие"}},
            "issues": [{"criterion": "consistent", "severity": "critical", "related": ["R-002"],
                        "quotes": ["Сумма перевода от 100 до 500 000 ₸", "Перевести 50 ₸"],
                        "problem": "Критерий приёмки использует сумму ниже минимума FR-2.",
                        "fix": "Исправить пример или границу."}],
            "overall": "Тестовая общая оценка."}


class FakeGemini(BaseHTTPRequestHandler):
    calls = 0

    def do_POST(self):  # noqa: N802
        FakeGemini.calls += 1
        body = json.loads(self.rfile.read(int(self.headers["Content-Length"])))
        if FakeGemini.calls == 1:   # первый запрос — имитируем лимит бесплатного тарифа
            self.send_response(429)
            self.end_headers()
            self.wfile.write(b'{"error":{"details":[{"retryDelay":"0s"}]}}')
            return
        prompt = body["contents"][0]["parts"][0]["text"]
        answer = {"candidates": [{"content": {"parts": [{"text": json.dumps(fake_model_answer(prompt),
                                                                            ensure_ascii=False)}]}}],
                  "usageMetadata": {"promptTokenCount": 10, "candidatesTokenCount": 5}}
        data = json.dumps(answer).encode()
        self.send_response(200)
        self.send_header("Content-Type", "application/json")
        self.send_header("Content-Length", str(len(data)))
        self.end_headers()
        self.wfile.write(data)

    def log_message(self, *a):
        pass


class TestSegmentAndRules(unittest.TestCase):
    def setUp(self):
        self.doc = segment(SAMPLE.read_text(encoding="utf-8"), str(SAMPLE))

    def test_segmentation_keeps_ids_and_lines(self):
        fr = [u for u in self.doc.units if u.src_id.startswith("FR-")]
        self.assertEqual([u.src_id for u in fr], ["FR-1", "FR-2", "FR-3"])
        self.assertEqual(fr[0].line_start, 5)

    def test_rules(self):
        sources = {i.source for i in run_rules(self.doc)}
        for rule in ("rule:vague-words", "rule:tbd", "rule:placeholder", "rule:http-status",
                     "rule:http-method", "rule:no-version"):
            self.assertIn(rule, sources)

    def test_quote_index(self):
        idx = QuoteIndex(self.doc.lines)
        self.assertEqual(idx.locate("Сумма перевода от 100 до 500 000 ₸"), 6)
        self.assertEqual(idx.locate("FR-2. Сумма перевода"), 6)          # без markdown-звёздочек
        self.assertIsNone(idx.locate("перевод с конвертацией в доллары по курсу"))


class TestFullRun(unittest.TestCase):
    def test_end_to_end_with_fake_llm(self):
        server = HTTPServer(("127.0.0.1", 0), FakeGemini)
        threading.Thread(target=server.serve_forever, daemon=True).start()
        port = server.server_address[1]
        with tempfile.TemporaryDirectory() as tmp:
            env = Path(tmp) / ".env"
            env.write_text(f"LLM_PROVIDER=gemini\nGEMINI_API_KEY=test\nGEMINI_MODEL=fake-model\n"
                           f"GEMINI_BASE_URL=http://127.0.0.1:{port}/v1beta\n", encoding="utf-8")
            out = Path(tmp) / "report.md"
            import os
            for k in ("LLM_PROVIDER", "GEMINI_API_KEY", "GEMINI_MODEL", "GEMINI_BASE_URL"):
                os.environ.pop(k, None)
            code = main([str(SAMPLE), "-o", str(out), "--env", str(env), "--no-cache"])
            server.shutdown()
            self.assertEqual(code, 0)
            report = out.read_text(encoding="utf-8")
            data = json.loads(out.with_suffix(".json").read_text(encoding="utf-8"))
        for section in ("## 1. Паспорт прогона", "## 2. Как агент нарезал требования",
                        "## 3. Проверка каждого требования", "## 4. Проверка всего набора требований",
                        "## 5. Сводка", "## 6. Итог"):
            self.assertIn(section, report)
        self.assertIn("gemini / fake-model", report)
        self.assertNotIn("этой фразы в документе нет", report)            # выдуманная цитата отброшена
        self.assertTrue(data["dropped_unverified"])
        self.assertIn("Нет, начинать разработку", report)                   # есть критичное противоречие
        self.assertGreaterEqual(FakeGemini.calls, 3)


if __name__ == "__main__":
    unittest.main()
