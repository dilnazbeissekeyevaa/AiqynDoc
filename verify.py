"""Проверка, что цитаты из замечаний модели действительно есть в документе.

Это защита от галлюцинаций: если модель «процитировала» то, чего в документе нет,
цитата отбрасывается, а замечание без единой подтверждённой цитаты не попадает в отчёт.
"""
from __future__ import annotations

import re
from difflib import SequenceMatcher

_TRANS = str.maketrans({"«": '"', "»": '"', "“": '"', "”": '"', "„": '"', "’": "'", "‘": "'",
                        "ё": "е", "Ё": "Е", "—": "-", "–": "-", "‑": "-", " ": " ",
                        " ": " ", "|": " ", "*": " ", "`": " "})


def norm(s: str) -> str:
    s = s.translate(_TRANS)
    return re.sub(r"\s+", " ", s).strip().lower()


class QuoteIndex:
    def __init__(self, lines: list[str]):
        parts, self.line_of = [], []
        for no, ln in enumerate(lines, 1):
            n = norm(ln)
            if not n:
                continue
            parts.append(n)
            self.line_of.extend([no] * (len(n) + 1))
        self.text = " ".join(parts)

    def locate(self, quote: str) -> int | None:
        """Номер строки, где начинается цитата, или None, если цитата не найдена."""
        q = re.sub(r"^\s*L\d+\|\s*", "", quote or "")
        q = norm(q).strip('"\' .,;:')
        if len(q) < 3:
            return None
        pos = self.text.find(q)
        if pos != -1:
            return self._line(pos)
        pieces = [p.strip('"\' .,;:') for p in re.split(r"\.\.\.|…", q)]
        pieces = [p for p in pieces if len(p) >= 4]
        if len(pieces) > 1:
            start, first = 0, None
            for p in pieces:
                k = self.text.find(p, start)
                if k == -1:
                    break
                first = k if first is None else first
                start = k + len(p)
            else:
                return self._line(first)
        if len(q) >= 20:
            sm = SequenceMatcher(None, self.text, q, autojunk=False)
            m = sm.find_longest_match(0, len(self.text), 0, len(q))
            if m.size >= 10:
                begin = max(0, m.a - m.b)
                window = self.text[begin:begin + len(q)]
                if SequenceMatcher(None, window, q, autojunk=False).ratio() >= 0.88:
                    return self._line(begin)
        return None

    def _line(self, pos: int) -> int:
        return self.line_of[min(pos, len(self.line_of) - 1)]


def verify_issues(issues, index: QuoteIndex, unit_ids: set):
    """Оставляет только замечания с подтверждёнными цитатами. Возвращает (kept, dropped)."""
    kept, dropped = [], []
    for it in issues:
        quotes, lines = [], []
        for q in it.quotes:
            ln = index.locate(q)
            if ln is not None:
                quotes.append(q.strip())
                lines.append(ln)
        it.unit_ids = [u for u in it.unit_ids if u in unit_ids]
        if quotes:
            it.quotes, it.lines, it.verified = quotes, lines, True
            kept.append(it)
        else:
            dropped.append(it)
    return kept, dropped
