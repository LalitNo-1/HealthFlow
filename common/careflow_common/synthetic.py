"""Synthetic-data guard.

HealthFlow must only ever process synthetic data. Identifier fields are already locked to
`SYN-` patterns by the schemas; this module additionally scans *free text* (and any other
string value) for things that look like real-world identifiers and rejects the event.

This is a defence-in-depth tripwire, not a PHI detector. False positives are acceptable
(the event is dead-lettered for a human to look at); false negatives are what we minimise.
"""

from __future__ import annotations

import re
from collections.abc import Iterator
from typing import Any

# Known synthetic tokens are stripped before scanning so they never trigger a pattern.
_SYNTHETIC_TOKEN = re.compile(r"\bSYN-[A-Za-z0-9-]+\b")

_PHI_PATTERNS: dict[str, re.Pattern[str]] = {
    "ssn_like": re.compile(r"\b\d{3}-\d{2}-\d{4}\b"),
    "email": re.compile(r"\b[\w.+-]+@[\w-]+\.[\w.-]+\b"),
    "phone_like": re.compile(r"(?<![\w-])\+?\d[\d\s().-]{8,}\d(?![\w-])"),
    "mrn_label": re.compile(r"\b(?:MRN|NHS|medical record)\s*(?:no\.?|number|#)?\s*[:#]?\s*\d{4,}", re.IGNORECASE),
    "long_digit_run": re.compile(r"\b\d{9,}\b"),
}


def _iter_strings(value: Any, path: str = "") -> Iterator[tuple[str, str]]:
    if isinstance(value, str):
        yield path or "$", value
    elif isinstance(value, dict):
        for k, v in value.items():
            yield from _iter_strings(v, f"{path}.{k}" if path else str(k))
    elif isinstance(value, (list, tuple)):
        for i, v in enumerate(value):
            yield from _iter_strings(v, f"{path}[{i}]")


def find_non_synthetic(value: Any) -> list[tuple[str, str]]:
    """Return (field_path, pattern_name) for every string that looks like real-world data.

    The matched text itself is deliberately NOT returned, so callers cannot log it.
    """
    hits: list[tuple[str, str]] = []
    for path, text in _iter_strings(value):
        scrubbed = _SYNTHETIC_TOKEN.sub(" ", text)
        for name, pattern in _PHI_PATTERNS.items():
            if pattern.search(scrubbed):
                hits.append((path, name))
    return hits
