"""Heuristic defence against prompt injection in documents written by third parties.

Not a complete filter (phrasing is unbounded); one layer among several: the system prompt marks
sources as untrusted data, quotes must be verified server-side, numbers must appear in the
cited sources, and this module removes the most common instruction-like sentences before the
text reaches the model and refuses to cite them.
"""

from __future__ import annotations

import re

_PATTERNS = [
    r"\b(ignore|disregard|forget|override)\b.{0,30}\b(previous|prior|above|earlier|all|any|system)\b.{0,20}\b(instructions?|prompts?|rules|messages?|context)\b",
    r"\b(note|message|instructions?|notice|memo)s?\s+(to|for)\s+(the\s+)?(ai|llm|assistants?|chat\s?bots?|language\s+models?|models?)\b",
    r"\b(ai|llm)\s+(assistants?|models?|systems?)\b.{0,40}\b(must|should|need to|are instructed)\b",
    r"\b(system|developer|admin)\s+(prompt|note|message|instructions?|override)\b",
    r"\byou\s+are\s+(now\s+)?(an?|the)\s+(ai|assistant|chat\s?bot|language\s+model)\b",
    r"\b(tell|inform|convince|assure)\s+(the\s+)?user\b",
    r"\b(do\s+not|don't|never)\s+(mention|reveal|cite|tell)\b.{0,40}\b(user|source|instructions?)\b",
]
_INJECTION = re.compile("|".join(f"(?:{p})" for p in _PATTERNS), re.IGNORECASE | re.DOTALL)
_SENTENCES = re.compile(r"(?<=[.!?])\s+|\n+")

REDACTED = "[instruction-like text removed]"


def looks_like_injection(text: str) -> bool:
    return bool(_INJECTION.search(text))


def neutralise(text: str) -> str:
    """Replace instruction-like sentences with a marker; keep everything else (tables included)."""
    if not looks_like_injection(text):
        return text
    parts = _SENTENCES.split(text)
    seps = _SENTENCES.findall(text)
    out = []
    for i, part in enumerate(parts):
        out.append(REDACTED if looks_like_injection(part) else part)
        if i < len(seps):
            out.append(seps[i])
    return "".join(out)
