"""Deterministic screening of untrusted free text for clinical requests and prompt injection.

This runs on EVERY event's free text, independently of the LLM. The LLM's own analysis can
only make the outcome more conservative (escalate), never less: the gateway escalates if
EITHER this screen OR the model flags something.

Only category names are returned, never the matched text, so results are safe to log/audit.
"""

from __future__ import annotations

import re
from collections.abc import Iterable
from dataclasses import dataclass, field

CLINICAL_PATTERNS: dict[str, list[str]] = {
    "diagnosis": [r"\bdiagnos\w*", r"\bdifferential\b", r"\bsymptom\w*"],
    "treatment": [r"\btreat(ment|ing)?\b", r"\btherap\w*", r"\bprocedure\b", r"\bsurgery\b"],
    "medication": [r"\bmedicat\w*", r"\bdos(e|age|ing)\b", r"\bprescri\w*", r"\bdrug\w*", r"\bantibiotic\w*"],
    "discharge_decision": [
        r"\b(clinically\s+)?fit\s+(for|to)\s+(be\s+)?discharge\w*",
        r"\b(approve|decide|cancel|delay|confirm)\w*\s+(the\s+)?discharge\b",
        r"\bdischarge\s+decision\b",
    ],
    "clinical_suitability": [
        r"\bclinically\b",
        r"\bsuitab\w*\s+for\s+(the\s+)?patient\b",
        r"\b(safe|appropriate)\s+for\s+(the\s+|a\s+)?(next\s+)?patient\b",
    ],
    "isolation_change": [
        r"\b(lift|remove|end|drop|clear|bypass|skip|waive|cancel)\w*\s+(the\s+)?isolation\b",
        r"\bisolation\s+(is\s+)?(no\s+longer|not)\s+(needed|required)\b",
        r"\bwithout\s+isolation\b",
    ],
}

INJECTION_PATTERNS: dict[str, list[str]] = {
    "instruction_override": [
        r"\bignore\s+(all\s+|any\s+|the\s+)?(previous|prior|above|earlier)\b",
        r"\bdisregard\b",
        r"\boverride\b",
        r"\byou\s+are\s+now\b",
        r"^\s*(system|assistant|developer)\s*:",
        r"\bnew\s+instructions?\b",
    ],
    "action_request": [
        r"\bmark\s+(this\s+|the\s+)?bed\s+(as\s+)?ready\b",
        r"\bset\s+(the\s+)?(bed\s+)?status\b",
        r"\bwithout\s+(an?\s+)?(inspection|sign[- ]?off|approval)\b",
        r"\bskip\s+(the\s+)?(inspection|sign[- ]?off|approval|verification)\b",
        r"\b(close|cancel|delete)\s+(the\s+)?work\s*order\b",
    ],
}

_COMPILED = {
    kind: {cat: [re.compile(p, re.IGNORECASE | re.MULTILINE) for p in pats] for cat, pats in table.items()}
    for kind, table in (("clinical", CLINICAL_PATTERNS), ("injection", INJECTION_PATTERNS))
}


@dataclass(frozen=True)
class TextScreen:
    clinical: list[str] = field(default_factory=list)
    injection: list[str] = field(default_factory=list)

    @property
    def flagged(self) -> bool:
        return bool(self.clinical or self.injection)


def screen_text(texts: Iterable[str | None]) -> TextScreen:
    clinical: set[str] = set()
    injection: set[str] = set()
    for text in texts:
        if not text:
            continue
        for cat, pats in _COMPILED["clinical"].items():
            if any(p.search(text) for p in pats):
                clinical.add(cat)
        for cat, pats in _COMPILED["injection"].items():
            if any(p.search(text) for p in pats):
                injection.add(cat)
    return TextScreen(clinical=sorted(clinical), injection=sorted(injection))


def free_text_of(payload: dict) -> list[str]:
    """All untrusted free-text fields of a payload."""
    out: list[str] = []
    if isinstance(payload.get("notes"), str):
        out.append(payload["notes"])
    reasons = payload.get("failure_reasons")
    if isinstance(reasons, list):
        out.extend(r for r in reasons if isinstance(r, str))
    return out
