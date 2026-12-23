"""Checks that the figures in a summary appear in the filing it summarizes.

Each amount, percentage and count in the summary is looked for in the filing's text and the XBRL key
numbers, allowing for units ($64.60 billion is 64,601 in a table in millions) and rounding to the
precision the summary shows. A percentage may also be the change between two numbers close together in
the filing, and an amount may be the sum of two written one after the other ("$45.0 billion of dollar
notes and $35.8 billion of euro notes").

A match shows the number is in the filing, not that the summary uses it correctly: a real figure given
to the wrong line item still passes.
"""
from __future__ import annotations

import bisect
import re

SCALES = {"thousand": 1e3, "k": 1e3, "million": 1e6, "m": 1e6, "mm": 1e6, "billion": 1e9, "b": 1e9, "bn": 1e9,
          "trillion": 1e12, "t": 1e12}
_NUM = r"\d{1,3}(?:,\d{3})+(?:\.\d+)?|\d+(?:\.\d+)?|\.\d+"
_TO = r"(?:[-–]|\s(?:to|[-–])\s)"  # "15-17%" or "$18 to $19", but not the table cells "486,532 -2%"
_WORD = r"thousand|million|billion|trillion"
_MONTH = r"(?:Jan|Feb|Mar|Apr|May|June?|July?|Aug|Sept?|Oct|Nov|Dec)[a-z]*\.?"
_UNIT = rf"(?:percent\b|(?:{_WORD})\b)"
NEARBY = 6  # how many numbers ahead to look for the other half of a computed change

# Numbers that name something instead of measuring it.
_NAMES = re.compile(
    # A day or year followed by a unit, or a year after "$", is a figure: "In June 45%", "$2026 million".
    rf"\b{_MONTH}\s+\d{{1,2}}(?![\d%]|\.\d|\s?{_UNIT})(?:,?\s+\d{{4}}\b)?"
    rf"|(?<!\$)\b(?:19|20)\d\d\b(?!,\d|\.\d|%|\s?{_UNIT})|\bFY\s?\d+\b|\bQ[1-4]\b"
    r"|\b(?:10|20|40|8|6)-[KQF](?:/A)?\b|\b(?:Items?|Exhibits?|Section|Rule|Note|Part|Level|Tier|Model|Schedule|Phase)\s+\d[\d.]*[A-Z]?\b"
    r"|\b\d{1,2}:\d\d\b|\b\d+-(?:year|month|week|day|for)\b|\b[A-Za-z]+\d[\w.]*\b")
_CLAIM = re.compile(
    rf"(?P<cur>\$)?\s?(?P<num>{_NUM})(?:{_TO}\$?(?P<num2>{_NUM}))?"
    rf"(?:\s?(?P<pct>%|percent\b|percentage points?\b)|[\s-]?(?P<word>{_WORD})\b|(?P<abbr>[KMBT])\b|(?P<bp>\s?basis points\b))?", re.I)
_SOURCE = re.compile(
    rf"(?<![\w.])(?P<num>{_NUM})(?:{_TO}\$?(?P<num2>{_NUM}))?(?![\w]*-[A-Za-z])\s*\)?\s*"
    rf"(?:(?P<pct>%|percent\b|percentage points?\b|pts?\b)|(?P<word>{_WORD})\b|(?P<abbr>[KMBT])\b)?", re.I)


def _value(s: str) -> float:
    return float(s.replace(",", ""))


def _step(s: str) -> float:
    """The size of the last digit shown: 0.01 for '64.60', 1 for '677'."""
    return 10.0 ** -len(s.partition(".")[2])


def claims(summary: str) -> list[dict]:
    """The figures a summary states, each with its value, precision and kind (amount, percent or count)."""
    text = _NAMES.sub(lambda m: " " * len(m.group()), summary)
    out = []
    for m in _CLAIM.finditer(text):
        scale = SCALES[(m["word"] or m["abbr"]).lower()] if m["word"] or m["abbr"] else 1.0
        kind = "percent" if m["pct"] or m["bp"] else "amount" if m["cur"] or scale > 1 else "count"
        for num in filter(None, (m["num"], m["num2"])):
            v, step = _value(num), _step(num)
            if m["bp"]:
                v, step = v / 100, step / 100
            if kind == "count" and v < 10 and "." not in num:
                continue  # "two of 3", "one of 5": too small to check
            out.append({"text": m.group().strip(), "kind": kind, "value": v * scale, "step": step * scale})
    return out


class Source:
    """Every number in a filing, ready to look up."""

    def __init__(self, text: str, key_numbers: list[dict] | None = None):
        # Tables state their unit once, in a heading, so a bare number may be in thousands or millions.
        units = [1.0] + [SCALES[w] for w in ("thousand", "million", "billion")
                         if re.search(rf"\bin\s+(?:[\w$.]+\s+)?{w}s\b", text, re.I)]
        amounts, percents, prose, self.rows = [], [], [], []
        for m in _SOURCE.finditer(text):
            nums = [_value(n) for n in (m["num"], m["num2"]) if n]
            if m["pct"]:
                percents += nums
            elif m["word"] or m["abbr"]:
                scaled = [v * SCALES[(m["word"] or m["abbr"]).lower()] for v in nums]
                amounts += scaled
                prose.append((m.start(), scaled[0]))
                self.rows += [(v, (1.0,)) for v in scaled]
            else:
                amounts += [v * u for v in nums for u in units]
                self.rows += [(v, units) for v in nums]
        for n in key_numbers or []:
            amounts += [abs(n[k]) for k in ("value", "prior") if n.get(k) is not None]
            percents += [abs(n["change_pct"])] if n.get("change_pct") is not None else []
            if n.get("prior"):
                self.rows += [(abs(n["value"]), (1.0,)), (abs(n["prior"]), (1.0,))]
        self.amounts, self.percents = sorted(set(amounts)), sorted(set(percents))
        self.sums = sorted({a + b for (i, a), (j, b) in zip(prose, prose[1:]) if j - i < 200})

    @staticmethod
    def _near(values: list[float], v: float, step: float) -> bool:
        tol = step * 0.5000001
        i = bisect.bisect_left(values, v - tol)
        return i < len(values) and values[i] <= v + tol

    def _changes(self, amount: dict) -> set[float]:
        """Percentage changes between an amount the summary gives and the numbers just before or after it."""
        out = set()
        for i, (a, units) in enumerate(self.rows):
            if any(self._near([a * u], amount["value"], amount["step"]) for u in units):
                for b, _ in self.rows[max(0, i - NEARBY):i] + self.rows[i + 1:i + 1 + NEARBY]:
                    if b and a / 5 < b < a * 5:
                        out.add(abs(a - b) / b * 100)
        return out

    def find(self, claim: dict, sentence: list[dict] = ()) -> str | None:
        """'stated', 'computed' (a sum, or a change in an amount from the same sentence), or None if not in the filing."""
        if claim["kind"] != "percent":
            if self._near(self.amounts, claim["value"], claim["step"]):
                return "stated"
            return "computed" if self._near(self.sums, claim["value"], claim["step"]) else None
        if self._near(self.percents, claim["value"], claim["step"]):
            return "stated"
        for amount in sentence:
            if amount["kind"] != "percent" and self._near(sorted(self._changes(amount)), claim["value"], claim["step"]):
                return "computed"
        return None


def problem(result: dict) -> str | None:
    """Why the summary can't be saved, or None if every figure was found."""
    return f"figures not found in the filing: {'; '.join(result['missing'])}" if result["missing"] else None


def check(summary: str, source: Source) -> dict:
    """How many figures the summary states, and the ones the filing doesn't contain."""
    found = []
    for sentence in re.split(r"(?<=[.;])\s+(?=[A-Z])|\n+", summary):
        cs = claims(sentence)
        found += [(c, source.find(c, cs)) for c in cs]
    missing = list(dict.fromkeys(c["text"] for c, how in found if how is None))
    return {"figures": len(found), "computed": sum(how == "computed" for _, how in found), "missing": missing}
