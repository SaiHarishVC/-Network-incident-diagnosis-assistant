"""L1 -> L4 role ladder: role-aware next checks, escalation routing,
escalation packets (the L3/L4 handoff document) and architect insights.

The ladder is what takes this use case "beyond L1/L2":
  L1 service desk        - verify with simple read-only commands
  L2 NOC                 - deeper state checks, provider liaison
  L3 senior engineer     - root-cause work, change correlation, advanced probes
  L4 network architect   - design implications, redundancy gaps, prevention
"""
from __future__ import annotations

from datetime import datetime

from app.config import LIMITS
from engine.correlation import Event
from tools import synthetic_data as W

TIER_ORDER = {"L1": 0, "L2": 1, "L3": 2, "L4": 3}

# Advanced checks only added for higher tiers (all read-only).
TIER_CHECKS: dict[str, list[dict]] = {
    "L3": [
        {"device": "$branch_router", "command": "show controllers Gi0/0/1 | include Optical",
         "purpose": "read optical RX/TX power to see physical degradation trend",
         "expected_result": "RX dBm below vendor threshold confirms media/provider fault"},
        {"device": "$branch_router", "command": "ping <provider-edge-ip> source Gi0/0/1 repeat 100",
         "purpose": "measure loss directly across the provider segment",
         "expected_result": ">2% loss across provider isolates the fault to the WAN circuit"},
        {"device": "$device", "command": "test eapol from a wired test client on the affected port",
         "purpose": "reproduce the 802.1X failure outside production clients",
         "expected_result": "failure reproduced with RADIUS timeout confirms server-side cause"},
    ],
    "L4": [
        {"device": "$site", "command": "review site exit design: circuits, routers, single points of failure",
         "purpose": "turn the incident into a design decision",
         "expected_result": "documented redundancy gap with an upgrade proposal"},
        {"device": "$site", "command": "review change-induced failure trend for the affected service",
         "purpose": "check whether repeats indicate process or architecture risk",
         "expected_result": "recurrence pattern documented in the architecture backlog"},
    ],
}

OWNER_ROUTING = {
    "provider_circuit": ("Provider Management / NorthLink Telecom (circuit ticket)", "L3"),
    "routing_adjacency": ("Core Routing team (L3)", "L3"),
    "authentication_service": ("NetOps-Identity (RADIUS owners)", "L3"),
    "dhcp_dns": ("Central Services team", "L2"),
    "wan_congestion": ("Capacity & Traffic Engineering", "L3"),
    "firewall_policy": ("NetOps-Security (firewall owners)", "L2"),
    "site_services": ("Site NOC duty officer", "L2"),
    "indeterminate": ("Senior Network Engineer for deeper diagnosis", "L3"),
}


def _fill(template: str, variables: dict) -> str:
    for key, value in variables.items():
        template = template.replace(key, str(value))
    return template


def build_next_checks(playbook_check_hints: list[dict], variables: dict,
                      tier: str, fault_domain: str) -> list[dict]:
    """Role-aware verification list: L1 sees simple checks; L3/L4 see more."""
    wanted = TIER_ORDER.get(tier, 0)
    checks = []
    for hint in playbook_check_hints:
        if TIER_ORDER.get(hint.get("tier_min", "L1"), 0) <= wanted:
            checks.append({
                "device": _fill(hint["device"], variables),
                "command": hint["command"],
                "purpose": hint["purpose"],
                "tier_min": hint.get("tier_min", "L1"),
                "expected_result": hint.get("expected_result", ""),
                "evidence_ids": hint.get("evidence_ids", []),
            })
    for extra_tier in ("L3", "L4"):
        if wanted >= TIER_ORDER[extra_tier]:
            for hint in TIER_CHECKS[extra_tier]:
                filled = {**hint, "command": _fill(hint["command"], variables),
                          "device": _fill(hint["device"], variables),
                          "tier_min": extra_tier}
                # domain-specific pruning
                if fault_domain.startswith("provider") and "eapol" in filled["command"]:
                    continue
                if fault_domain == "authentication_service" and "Optical" in filled["command"]:
                    continue
                checks.append(filled)
    return checks


def severity_for(domain: str, updown_criticals: int, site: str) -> str:
    site_down = updown_criticals >= 2
    if site_down and site and W.SITES.get(site, {}).get("type") == "branch":
        return "P2"
    if domain in {"authentication_service", "dhcp_dns"}:
        return "P3"
    if domain in {"wan_congestion", "firewall_policy"}:
        return "P3"
    return "P2" if site_down else "P3"


def route_escalation(fault_domain: str, confidence: float, split: bool,
                     tier: str, severity: str) -> dict:
    """Who should own this next, and why."""
    owner, owner_tier = OWNER_ROUTING.get(fault_domain, OWNER_ROUTING["indeterminate"])
    current = TIER_ORDER.get(tier, 0)
    target = TIER_ORDER.get(owner_tier, 2)
    if severity == "P2" and target < TIER_ORDER["L3"]:
        owner_tier = "L3"
    if split:
        rationale = ("Evidence is split between two fault domains; route to "
                     f"{owner} to run both verification workstreams.")
    elif confidence >= 0.75:
        rationale = ("High-confidence diagnosis with grounded evidence; "
                     f"{owner} can act on the packet directly.")
    elif confidence >= LIMITS.confidence_unknown_floor:
        rationale = (f"Moderate confidence ({confidence:.2f}); {owner} should "
                     "verify the listed checks before acting.")
    else:
        rationale = ("Insufficient evidence for a confident domain; "
                     f"{owner} must gather more data first.")
    return {"escalate_to": owner, "tier": owner_tier, "rationale": rationale}


def build_escalation_packet(summary: str, timeline: list[dict],
                            hypotheses: list[dict], ruled_out: list[str],
                            verification_steps: list[str],
                            fault_domain: str, confidence: float,
                            split: bool, severity: str, tier: str) -> dict:
    routing = route_escalation(fault_domain, confidence, split, tier, severity)
    return {
        "summary": summary,
        "suggested_owner_tier": routing["tier"],
        "severity": severity,
        "timeline": timeline,
        "ruled_out_domains": ruled_out,
        "hypotheses": hypotheses,
        "verification_steps": verification_steps,
        "requires_human_approval": True,   # nothing is auto-executed, ever
    }, routing


def architect_insights(evidence_pack: list[dict], site: str | None,
                       fault_domain: str, changes: list[dict],
                       change_evidence_ids: list[str] | None = None) -> list[dict]:
    """Deterministic design-level findings for L4/architect readers."""
    insights: list[dict] = []
    topo_eids = [ev["evidence_id"] for ev in evidence_pack
                 if ev["tool"] == "get_topology" and ev["ok"]]
    change_eids = change_evidence_ids or []
    circuits = []
    for ev in evidence_pack:
        if ev["tool"] == "get_topology" and ev["ok"]:
            circuits.extend(ev["result"].get("wan_circuits", []))
    if circuits and any(c.get("single_homed") for c in circuits):
        insights.append({
            "finding": "Single-homed branch exit (single point of failure)",
            "detail": "The site has exactly one WAN circuit and one exit path; "
                      "any circuit fault is a full site outage.",
            "evidence_ids": topo_eids,
            "recommendation": "Add a second circuit from a diverse provider or an "
                              "LTE backup with automatic failover.",
        })
    fw = [d for d, meta in W.DEVICES.items() if "firewall" in meta["role"]]
    if len(fw) == 1:
        insights.append({
            "finding": "Single perimeter firewall instance at the data centre",
            "detail": f"All inter-zone traffic depends on {fw[0]}; its failure "
                      "blocks every site at once.",
            "evidence_ids": topo_eids,
            "recommendation": "Deploy a redundant firewall pair (HA) with state sync.",
        })
    if fault_domain == "authentication_service":
        radius = [d for d, meta in W.DEVICES.items() if "RADIUS" in meta["role"]]
        if len(radius) == 1:
            insights.append({
                "finding": "Authentication single point of failure",
                "detail": f"802.1X depends on one RADIUS server ({radius[0]}); a "
                          "failed certificate renewal locks out ports network-wide.",
                "evidence_ids": change_eids,
                "recommendation": "Run secondary RADIUS servers and pre-validate "
                                  "certificate rollovers in an HA pair.",
            })
    if fault_domain == "authentication_service" and changes:
        insights.append({
            "finding": "Change-induced outage risk",
            "detail": f"This incident aligns with change(s) {', '.join(c['change_id'] for c in changes)}; "
                      "the change window lacked a pre-validated rollback.",
            "evidence_ids": change_eids,
            "recommendation": "Require dry-run certificate rollover and automatic "
                              "rollback triggers for identity-service changes.",
        })
    return insights
