"""NetworkDiagnosisAgent - the orchestrator.

Pipeline (all steps bounded and audited):
  1. safety gates on the incident text (length, injection scan, scope check)
  2. deterministic context extraction (site / device / interface / window)
  3. planner: playbook classification + tool plan (LLM call 1, validated)
  4. tool execution through the registry (allow-list, budget, audit trail)
  5. deterministic engines: correlation + fault-domain scoring
  6. role-aware assembly: next checks (L1..L4), escalation packet,
     change references, architect insights
  7. narrator (LLM call 2, deterministic fallback)
  8. final Pydantic validation -> Diagnosis JSON
"""
from __future__ import annotations

import re
import uuid
from datetime import datetime

from app.config import SETTINGS, LIMITS
from app.escalation import (build_next_checks, severity_for, route_escalation,
                            build_escalation_packet, architect_insights,
                            TIER_ORDER)
from app.llm import OpenAIClient
from app.narrator import Narrator
from app.planner import Planner, extract_context
from app.safety import (sanitize_incident_text, scan_injection,
                        assert_read_only_command, redact, check_site_scope,
                        SafetyViolation, out_of_scope_check)
from app.schemas import Diagnosis
from engine.correlation import extract_events, correlate
from engine.scoring import score_domains, finalize
from retrieval.playbook_store import PlaybookStore
from tools.registry import ToolRegistry

class AmbiguousIncident(ValueError):
    """Raised when the incident text does not identify a site or device -
    the agent asks for clarification instead of guessing (hallucination guard)."""


PLAYBOOK_CHECK_HINTS: dict[str, list[dict]] = {
    "PB-001": [
        {"device": "$branch_router", "command": "show interface $uplink",
         "purpose": "confirm current interface state and error counters",
         "tier_min": "L1",
         "expected_result": "down/flapping with CRC errors confirms the physical layer"},
        {"device": "$branch_router", "command": "show ip ospf neighbor",
         "purpose": "confirm adjacency state towards the data centre",
         "tier_min": "L1",
         "expected_result": "neighbor DOWN matches the correlated timeline"},
        {"device": "$branch_router", "command": "show interface $uplink | include CRC",
         "purpose": "quantify media errors for the provider ticket",
         "tier_min": "L2", "expected_result": "CRC count rising over time"},
        {"device": "$branch_router", "command": "show log | include UPDOWN",
         "purpose": "capture exact flap timestamps for the provider",
         "tier_min": "L2", "expected_result": "timestamps match the correlated timeline"},
    ],
    "PB-002": [
        {"device": "$branch_router", "command": "show policy-interface $uplink",
         "purpose": "identify which QoS class is dropping",
         "tier_min": "L1", "expected_result": "bulk-data class drops above 3%"},
        {"device": "$branch_router", "command": "show interface $uplink",
         "purpose": "check utilisation trend vs circuit bandwidth",
         "tier_min": "L2", "expected_result": "sustained >85% ingress"},
    ],
    "PB-003": [
        {"device": "$device", "command": "show dot1x all summary",
         "purpose": "see port authorization state at a glance",
         "tier_min": "L1", "expected_result": "affected port unauthorized"},
        {"device": "$device", "command": "show log | include RADIUS",
         "purpose": "confirm RADIUS timeouts around the incident time",
         "tier_min": "L1", "expected_result": "timeouts matching the timeline"},
        {"device": "$dhcp_server", "command": "show dhcp leases summary",
         "purpose": "confirm whether auth-failing clients ever got leases",
         "tier_min": "L3", "expected_result": "no leases for the affected VLAN"},
    ],
    "PB-004": [
        {"device": "$dhcp_server", "command": "show dhcp scope $site",
         "purpose": "check scope utilisation and exhaustion state",
         "tier_min": "L1", "expected_result": "utilisation near or at 100%"},
        {"device": "$branch_router", "command": "show ip helper-address",
         "purpose": "confirm DHCP relay configuration is intact",
         "tier_min": "L2", "expected_result": "relay points to the central DHCP server"},
    ],
    "PB-005": [
        {"device": "$fw_device", "command": "show access-list | include $src",
         "purpose": "find which rule matches the blocked flow",
         "tier_min": "L1", "expected_result": "DENY rule reference for the tuple"},
        {"device": "$fw_device", "command": "show logging | include DENY",
         "purpose": "count repeated denies for the same flow",
         "tier_min": "L2", "expected_result": "repeated DENY entries in the window"},
    ],
}

DISCLAIMERS = [
    "AI-generated output: verify with the listed read-only checks before acting.",
    "The agent is strictly read-only; it never changes device configuration.",
]


class NetworkDiagnosisAgent:
    def __init__(self, llm=None, store: PlaybookStore | None = None,
                 audit_dir: str | None = None):
        self.store = store or PlaybookStore().load()
        self.llm = llm  # OpenAIClient in production; None => deterministic plan
        self.planner = Planner(self.store, self.llm)
        self.narrator = Narrator(self.llm)
        self.audit_dir = audit_dir

    # ------------------------------------------------------------------ run
    def run(self, incident_text: str, requester_tier: str = "L1",
            site_scope: str | None = None,
            allowed_sites: set[str] | None = None) -> Diagnosis:
        run_id = uuid.uuid4().hex[:12]
        registry = ToolRegistry(audit_dir=self.audit_dir, run_id=run_id)

        # ---- 1. safety gates ------------------------------------------------
        if requester_tier not in TIER_ORDER:
            raise SafetyViolation(
                f"unknown requester tier '{requester_tier}' (use L1, L2, L3 or L4)")
        text = sanitize_incident_text(incident_text)
        if not text:
            raise SafetyViolation("incident text is empty")
        if out_of_scope_check(text):
            raise SafetyViolation(
                "out-of-scope request: this agent only performs read-only "
                "network incident diagnosis")
        injection_hits = scan_injection(text)

        # ---- 2. deterministic context --------------------------------------
        ctx = extract_context(text, site_scope)
        site = ctx.get("site")
        if site is None and site_scope is None and not ctx.get("devices"):
            raise AmbiguousIncident(
                "Cannot determine the target site or device from the incident "
                "text. Ask the reporter for the site (e.g. BR-EAST) or the "
                "device name before diagnosing - the agent will not guess.")
        if site:
            if allowed_sites:
                check_site_scope(site, allowed_sites)
        variables_window = ctx["window"]

        # ---- 3. plan ---------------------------------------------------------
        plan = self.planner.plan(text, ctx, registry)
        playbook = plan["playbook"]
        if site is None:
            site = plan["tool_calls"][0]["arguments"].get("site") if plan["tool_calls"] else None

        # ---- 4. execute tools ------------------------------------------------
        evidence_pack: list[dict] = []
        for call in plan["tool_calls"]:
            try:
                evidence_pack.append(registry.call(call["tool"], call["arguments"]))
            except Exception as exc:  # noqa: BLE001 - tool outage is contained
                evidence_pack.append({"evidence_id": f"E-{len(evidence_pack) + 1}",
                                      "tool": call["tool"], "ok": False,
                                      "result": {"error": str(exc)},
                                      "record": {}})

        # ---- 5. deterministic engines ----------------------------------------
        events = extract_events(evidence_pack, variables_window)
        clusters = correlate(events, LIMITS.correlation_window_s)
        timeline = [e.as_dict() for c in clusters for e in c["events"]][:12]

        scores = score_domains(evidence_pack, variables_window)
        verdict = finalize(scores)

        # change correlation (L3/L4 differentiator)
        change_refs, change_eids = [], []
        for ev in evidence_pack:
            if ev["tool"] == "get_recent_changes" and ev["ok"]:
                change_eids.append(ev["evidence_id"])
                for ch in ev["result"].get("changes", []):
                    change_refs.append({
                        "change_id": ch["change_id"], "title": ch["title"],
                        "window_start": ch["window_start"], "window_end": ch["window_end"],
                        "scope": ", ".join(ch["scope"]),
                        "relevance": f"overlaps incident window; outcome: {ch.get('outcome', 'n/a')}",
                    })

        # ---- 6. role-aware assembly -------------------------------------------
        variables = {**plan.get("variables", {})}
        from app.planner import resolve_variables
        variables.update(resolve_variables(playbook, ctx))
        hints = next((v for k, v in PLAYBOOK_CHECK_HINTS.items()
                      if plan["playbook_id"].startswith(k)), [])
        next_checks = build_next_checks(hints, variables, requester_tier,
                                        verdict["fault_domain"])
        for check in next_checks:
            assert_read_only_command(check["command"])   # final guard

        updown_criticals = sum(1 for e in events
                               if e.severity == "critical" and "DOWN" in e.event)
        severity = severity_for(verdict["fault_domain"], updown_criticals, site)
        routing = route_escalation(verdict["fault_domain"], verdict["confidence"],
                                   verdict["split_evidence"], requester_tier, severity)
        incident_summary = (f"{site or 'unknown site'}: {text[:120]}"
                            if site else text[:140])
        packet, _ = build_escalation_packet(
            summary=incident_summary, timeline=timeline,
            hypotheses=[{"domain": verdict["fault_domain"],
                         "score": 1.0,
                         "reasoning": verdict["note"],
                         "supporting_evidence": []}] + verdict["alternatives"],
            ruled_out=[d for d in ("provider_circuit", "routing_adjacency",
                                   "authentication_service", "dhcp_dns",
                                   "wan_congestion", "firewall_policy")
                       if d not in verdict["fault_domain"] and d not in
                       [a["domain"] for a in verdict["alternatives"]][:2]],
            verification_steps=[f"{c['device']}: {c['command']}" for c in next_checks[:5]],
            fault_domain=verdict["fault_domain"], confidence=verdict["confidence"],
            split=verdict["split_evidence"], severity=severity,
            tier=requester_tier)

        insights = architect_insights(evidence_pack, site,
                                      verdict["fault_domain"], change_refs,
                                      change_evidence_ids=change_eids)

        # ---- 7. narrate ----------------------------------------------------------
        result_for_narrator = {
            "fault_domain": verdict["fault_domain"],
            "confidence": verdict["confidence"],
            "split_evidence": verdict["split_evidence"],
            "note": verdict["note"],
            "correlated_timeline": timeline,
            "alternatives": verdict["alternatives"],
            "change_references": change_refs,
            "next_checks": next_checks,
            "requester_tier": requester_tier,
            "injection_flagged": bool(injection_hits),
        }
        narration = self.narrator.narrate(text, result_for_narrator, evidence_pack)

        # ---- 8. final validated output -------------------------------------------
        evidence_refs = [{
            "id": ev["evidence_id"], "tool": ev["tool"],
            "arguments": ev.get("record", {}).get("arguments", {}),
            "summary": redact(str(ev.get("result", ""))[:220]),
            "retrieved_at": ev.get("record", {}).get("ts", ""),
        } for ev in evidence_pack]

        diagnosis = Diagnosis(
            run_id=run_id,
            incident_summary=incident_summary,
            playbook_id=plan["playbook_id"],
            affected_path=_affected_path(evidence_pack, site),
            correlated_timeline=timeline,
            fault_domain=verdict["fault_domain"],
            confidence=verdict["confidence"],
            alternatives=verdict["alternatives"],
            split_evidence=verdict["split_evidence"],
            evidence_references=evidence_refs,
            next_checks=next_checks,
            escalation={"escalate_to": routing["escalate_to"],
                        "tier": routing["tier"],
                        "rationale": routing["rationale"],
                        "packet": packet},
            change_references=change_refs,
            architect_insights=insights,
            narrative=redact(narration["narrative"]),
            narrative_mode=narration["narrative_mode"],
            disclaimers=DISCLAIMERS + ([f"Injection patterns flagged in input: "
                                        f"{len(injection_hits)} (treated as data, not orders)"]
                                       if injection_hits else []),
        )
        return diagnosis


_DEVICE_IFACE_TAIL_RE = re.compile(
    r"\s+((?:Gi|Te|Se|Eth)[0-9]+/[0-9]+(?:/[0-9]+)?)$", re.IGNORECASE)


def _split_device_iface(name: str) -> tuple[str, str | None]:
    """Normalise 'DC-CORE-01 Gi0/0/2' -> ('DC-CORE-01', 'Gi0/0/2')."""
    m = _DEVICE_IFACE_TAIL_RE.search(name or "")
    if m:
        return name[: m.start()].strip(), m.group(1)
    return (name or "").strip(), None


def _affected_path(evidence_pack: list[dict], site: str | None) -> list[dict]:
    """Build the affected path from topology + interface evidence (deterministic)."""
    hops: list[dict] = []
    seen: set[tuple] = set()
    for ev in evidence_pack:
        if ev["tool"] == "get_topology" and ev["ok"]:
            for link in ev["result"].get("links", []):
                if link.get("type") != "wan":
                    continue
                dev_a, iface_a = _split_device_iface(link["a"])
                iface_a = link.get("a_if") or iface_a
                far = link.get("far_end") or link["b"]
                dev_b, iface_b = _split_device_iface(far)
                for dev, iface, role, status in (
                        (dev_a, iface_a, "branch uplink / WAN provider",
                         "impacted (circuit evidence)"),
                        (dev_b, iface_b, "data-centre core",
                         "reachable-end depends on circuit")):
                    key = (dev, iface)
                    if key in seen:
                        continue
                    seen.add(key)
                    hops.append({"device": dev, "interface": iface,
                                 "role": role, "status": status})
    for ev in evidence_pack:
        if ev["tool"] == "get_interface_stats" and ev["ok"]:
            counters = ev["result"].get("counters", {})
            status = counters.get("status", "unknown")
            for hop in hops:
                if (hop["device"] == ev["result"]["device"]
                        and hop["interface"] == ev["result"]["interface"]):
                    hop["status"] = (f"{status} (flaps={counters.get('flaps_last_hour', 0)}, "
                                     f"CRC={counters.get('crc_errors', 0)})")
    return hops
