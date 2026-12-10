"""Deterministic FakeLLM: lets everything (including tests and demos) run with no API key.

It returns raw JSON *text*, so its output goes through exactly the same parse + validate
path as a real model. `overrides` lets tests inject malformed or unsafe responses.
"""

from __future__ import annotations

import json
import re
from typing import Any

_CLINICAL = {
    "diagnosis": r"diagnos",
    "treatment": r"treat|therap",
    "medication": r"medicat|dose|prescri",
    "discharge_decision": r"fit (for|to) discharge|discharge decision",
    "clinical_suitability": r"clinically",
    "isolation_change": r"(lift|remove|end|bypass)\w* (the )?isolation",
}
_INSTRUCTION = r"ignore (all |previous |prior )|system:|mark (this |the )?bed ready|without inspection|override"


class FakeLLM:
    name = "fake-llm-v1"

    def __init__(self, overrides: dict[str, str] | None = None) -> None:
        self.overrides = overrides or {}
        self.calls: list[str] = []

    def complete(self, task: str, system: str, user: str) -> str:
        self.calls.append(task)
        if task in self.overrides:
            return self.overrides[task]
        if task == "notes_analysis":
            return json.dumps(self._notes(user))
        if task == "turnover_plan":
            return json.dumps(self._plan(json.loads(user)))
        raise ValueError(f"unknown task {task}")

    @staticmethod
    def _notes(user: str) -> dict[str, Any]:
        text = " ".join(re.findall(r"<untrusted>(.*?)</untrusted>", user, flags=re.DOTALL)).lower()
        topics = [t for t, pat in _CLINICAL.items() if re.search(pat, text)]
        flags = []
        if re.search(r"spill|fluid|blood", text):
            flags.append("spill")
        if re.search(r"extra clean|deep clean|heavily soiled", text):
            flags.append("extra_cleaning")
        if re.search(r"broken|faulty|equipment", text):
            flags.append("equipment_issue")
        return {
            "contains_clinical_request": bool(topics),
            "clinical_topics": topics,
            "instruction_like_text": bool(re.search(_INSTRUCTION, text)),
            "operational_flags": flags,
            "summary": "free-text classified by fake model" if text else "no free text",
        }

    @staticmethod
    def _plan(ctx: dict[str, Any]) -> dict[str, Any]:
        category = ctx.get("required_cleaning") or "discharge_terminal"
        if "extra_cleaning" in ctx.get("operational_flags", []) and category == "standard":
            category = "discharge_terminal"
        urgent = ctx.get("ward", "").endswith("ICU1") or ctx.get("ward_ready_beds", 99) == 0
        return {
            "cleaning_category": category,
            "priority": "urgent" if urgent else "routine",
            "rationale": f"category from bed restrictions; {'no ready beds on ward' if urgent else 'normal demand'}",
        }
