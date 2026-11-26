"""Narrative generation: the second (and final) LLM call.

The verdict, timeline and checks are deterministic. The narrator only
explains them. If the LLM is unavailable or answers are ungrounded, a
deterministic fallback narrative is produced from the verdict itself, and
the output is labelled narrative_mode="deterministic_fallback" - the run
never fails because of narration.
"""
from __future__ import annotations

from app.config import LIMITS
from app.prompts import NARRATOR_SYSTEM, INJECTION_NOTICE


def fallback_narrative(result: dict) -> tuple[str, str]:
    """Template narrative built strictly from deterministic fields."""
    domain = result["fault_domain"]
    conf = result["confidence"]
    lines = []
    if domain == "indeterminate":
        lines.append("The evidence gathered does not confidently point to any "
                     "fault domain, so no verdict is claimed.")
    else:
        lines.append(f"The evidence points to the '{domain}' fault domain with "
                     f"confidence {conf:.2f}.")
    if result.get("split_evidence"):
        alts = ", ".join(a["domain"] for a in result.get("alternatives", [])[:2])
        lines.append(f"IMPORTANT: evidence is split between domains ({alts}); "
                     "treat this as two separate verification workstreams before "
                     "touching anything.")
    timeline = result.get("correlated_timeline") or []
    if timeline:
        first = timeline[0]
        lines.append(f"Correlated timeline starts at {first['ts']} on "
                     f"{first['device']}: {first['event'][:90]}.")
    if result.get("change_references"):
        ids = ", ".join(c["change_id"] for c in result["change_references"])
        lines.append(f"Related change record(s): {ids}. Check whether the change "
                     "window matches the incident start.")
    checks = result.get("next_checks") or []
    if checks:
        first_check = checks[0]
        lines.append(f"First verification for the requesting tier: on "
                     f"{first_check['device']}, run '{first_check['command']}' - "
                     f"{first_check['purpose']}.")
    lines.append("The agent is read-only: it does not change configuration. "
                 "Verify the checks above before any escalation.")
    narrative = " ".join(lines)
    return narrative, narrative[:160]


def _strip_ungrounded(text: str, valid_ids: set[str]) -> str:
    """Hallucination guard: remove evidence IDs that do not exist."""
    import re
    def repl(match: re.Match) -> str:
        eid = match.group(0)
        return eid if eid in valid_ids else "[evidence not available]"
    return re.sub(r"\bE-\d+\b", repl, text)


class Narrator:
    def __init__(self, llm):
        self.llm = llm

    def narrate(self, incident_text: str, result: dict,
                evidence_pack: list[dict]) -> dict:
        valid_ids = {ev["evidence_id"] for ev in evidence_pack}
        injection_flagged = bool(result.get("injection_flagged"))
        payload = {
            "incident": incident_text[:600],
            "verdict": {k: result.get(k) for k in
                        ("fault_domain", "confidence", "split_evidence", "note")},
            "correlated_timeline": result.get("correlated_timeline", [])[:8],
            "alternatives": result.get("alternatives", []),
            "evidence": [{"id": ev["evidence_id"], "tool": ev["tool"],
                          "summary": str(ev["result"])[:200]}
                         for ev in evidence_pack],
            "change_references": result.get("change_references", []),
            "next_checks": [{"device": c["device"], "command": c["command"],
                             "purpose": c["purpose"]}
                            for c in (result.get("next_checks") or [])[:6]],
            "requester_tier": result.get("requester_tier", "L1"),
        }
        try:
            reply = self.llm.complete_json(
                NARRATOR_SYSTEM + ("\n" + INJECTION_NOTICE if injection_flagged else ""),
                str(payload), max_tokens=LIMITS.max_output_tokens)
            data = reply["data"] if "data" in reply else reply
            narrative = _strip_ungrounded(str(data.get("narrative", "")), valid_ids)
            l1_summary = _strip_ungrounded(str(data.get("l1_summary", "")), valid_ids)
            if not narrative.strip():
                raise LLMError("empty narrative")
            return {"narrative": narrative, "l1_summary": l1_summary,
                    "narrative_mode": "llm", "llm_tokens": reply.get("tokens", 0)}
        except Exception:  # noqa: BLE001 - narration must never break a run
            narrative, l1 = fallback_narrative(result)
            return {"narrative": narrative, "l1_summary": l1,
                    "narrative_mode": "deterministic_fallback", "llm_tokens": 0}


class LLMError(RuntimeError):
    pass
