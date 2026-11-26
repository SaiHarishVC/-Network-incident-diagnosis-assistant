"""Deterministic fault-domain hypothesis ranking.

Scores every candidate fault domain from the actual tool evidence using
transparent, fixed rules. The model never invents the verdict - it only
explains the verdict this engine produced. Split-evidence detection flags
when two domains both have strong support.
"""
from __future__ import annotations

from datetime import datetime

from app.config import LIMITS

DOMAINS = {
    "provider_circuit", "routing_adjacency", "authentication_service",
    "dhcp_dns", "wan_congestion", "firewall_policy", "site_services",
}


class DomainScores:
    def __init__(self) -> None:
        self.scores: dict[str, float] = {}
        self.evidence: dict[str, list[str]] = {}
        self.reasons: dict[str, list[str]] = {}

    def add(self, domain: str, weight: float, reason: str,
            evidence_ids: list[str]) -> None:
        self.scores[domain] = round(min(1.0, self.scores.get(domain, 0.0) + weight), 3)
        self.evidence.setdefault(domain, [])
        for e in evidence_ids:
            if e not in self.evidence[domain]:
                self.evidence[domain].append(e)
        self.reasons.setdefault(domain, []).append(reason)

    def ranked(self) -> list[tuple[str, float]]:
        return sorted(self.scores.items(), key=lambda kv: kv[1], reverse=True)


def _updown_criticals(logs: list[dict]) -> int:
    return sum(1 for l in logs if l["severity"] == "critical"
               and "changed state to DOWN" in l["message"])


def score_domains(evidence_pack: list[dict],
                  window: tuple[datetime, datetime]) -> DomainScores:
    """Apply fixed signal rules over the retrieved evidence."""
    s = DomainScores()

    def in_window(ts: str) -> bool:
        try:
            return window[0] <= datetime.fromisoformat(ts) <= window[1]
        except Exception:  # noqa: BLE001
            return False

    all_logs: list[tuple[str, dict, str]] = []     # (evidence_id, line, device)
    ospf_down_ts: list[tuple[str, str]] = []       # (evidence_id, ts)
    stats_seen: list[tuple[str, dict, str]] = []   # (eid, counters, interface)
    circuits: list[tuple[str, dict]] = []          # (eid, circuit)
    scopes: list[tuple[str, dict]] = []
    dns_bad: list[tuple[str, str]] = []
    fw_deny = 0
    fw_hits = 0
    changes: list[tuple[str, dict]] = []

    for ev in evidence_pack:
        eid, tool, result, ok = ev["evidence_id"], ev["tool"], ev["result"], ev["ok"]
        if not ok:
            continue
        if tool == "get_device_logs":
            for line in result.get("lines", []):
                if in_window(line["ts"]):
                    all_logs.append((eid, line, result.get("device", "?")))
        elif tool == "get_routing_state":
            for nb in result.get("ospf_neighbors", []):
                ts = nb.get("last_state_change") or ""
                if ts and in_window(ts) and nb.get("state") != "FULL":
                    ospf_down_ts.append((eid, ts))
        elif tool == "get_interface_stats":
            stats_seen.append((eid, result.get("counters", {}), result.get("interface", "")))
        elif tool == "get_topology":
            for c in result.get("wan_circuits", []):
                circuits.append((eid, c))
        elif tool == "get_dhcp_dns_status":
            for sc in result.get("dhcp_scopes", []):
                scopes.append((eid, sc))
            for dc in result.get("dns_checks", []):
                if dc.get("resolves") is False:
                    dns_bad.append((eid, dc.get("record", "?")))
        elif tool == "get_firewall_logs":
            for f in result.get("flows", []):
                if f.get("action") == "DENY":
                    fw_deny += 1
                    fw_hits += int(f.get("hits", 1))
        elif tool == "get_recent_changes":
            for ch in result.get("changes", []):
                if datetime.fromisoformat(ch["window_start"]) <= window[1] and \
                        datetime.fromisoformat(ch["window_end"]) >= window[0]:
                    changes.append((eid, ch))

    # OSPF DOWN log lines count as routing evidence (no routing-state call needed)
    for eid, line, _dev in all_logs:
        msg = line["message"].upper()
        if "OSPF" in msg and ("DOWN" in msg or "DEAD TIMER" in msg) \
                and "ADJCHG" in msg:
            ospf_down_ts.append((eid, line["ts"]))

    # ---- physical / provider signals ----
    # Flap evidence can come from device logs or interface counters; the same
    # physical flaps must NOT be double-counted, so we take the strongest single
    # representation.
    updown_crit = _updown_criticals([line for _, line, _d in all_logs])
    log_flap_score = 0.0
    log_flap_ids: list[str] = []
    if updown_crit >= 2:
        log_flap_score = 0.40
        log_flap_ids = sorted({eid for eid, line, _d in all_logs
                               if line["severity"] == "critical"
                               and "changed state to DOWN" in line["message"]})
    elif updown_crit == 1:
        log_flap_score = 0.25
        log_flap_ids = sorted({eid for eid, line, _d in all_logs
                               if line["severity"] == "critical"
                               and "changed state to DOWN" in line["message"]})

    stats_flap_score = 0.0
    stats_flap_ids: list[str] = []
    for eid, counters, iface in stats_seen:
        if (counters.get("flaps_last_hour") or 0) >= 2 and in_window(counters.get("last_flap", "")):
            stats_flap_score = 0.35
            stats_flap_ids.append(eid)
        if (counters.get("crc_errors") or 0) > 500 or (counters.get("input_errors") or 0) > 200:
            s.add("provider_circuit", 0.20,
                  f"media errors on {iface}: CRC={counters.get('crc_errors')} "
                  f"input_errors={counters.get('input_errors')}", [eid])
        if (counters.get("input_util_pct") or 0) >= 85 and \
                (counters.get("shaper_drops_pct") or 0) >= 3:
            s.add("wan_congestion", 0.45,
                  f"{iface} at {counters.get('input_util_pct')}% ingress with "
                  f"{counters.get('shaper_drops_pct')}% shaper drops", [eid])

    flap_score = max(log_flap_score, stats_flap_score)
    if flap_score > 0:
        flap_ids = sorted(set(log_flap_ids) | set(stats_flap_ids))
        if log_flap_score >= stats_flap_score and log_flap_score > 0:
            n = updown_crit
            s.add("provider_circuit", flap_score,
                  f"{n} link-DOWN event(s) in window: interface flapping", flap_ids)
        else:
            s.add("provider_circuit", flap_score,
                  "flap evidence from interface counters", flap_ids)

    for eid, circuit in circuits:
        status = (circuit.get("last_known_status") or "").lower()
        if any(k in status for k in ("degrade", "down", "fibre", "outage")):
            s.add("provider_circuit", 0.20,
                  f"circuit {circuit.get('circuit')} provider status: "
                  f"\"{circuit.get('last_known_status')}\"", [eid])

    # ---- routing signals (correlation aware) ----
    # correlate OSPF down with link flaps within +/- correlation window
    for eid, ts in ospf_down_ts:
        near_flap = False
        for _, line, _d in all_logs:
            if "changed state to DOWN" in line["message"] and \
                    abs((datetime.fromisoformat(line["ts"]) -
                         datetime.fromisoformat(ts)).total_seconds()) <= LIMITS.correlation_window_s:
                near_flap = True
                break
        if near_flap:
            s.add("provider_circuit", 0.15,
                  f"OSPF drop at {ts} sits inside the flap window: shared physical cause",
                  [eid])
            s.add("routing_adjacency", 0.10,
                  "adjacency drop is a consequence of the physical flap, not routing config",
                  [])
        else:
            s.add("routing_adjacency", 0.45,
                  "OSPF neighbour down with a stable interface: routing-domain fault", [])

    # ---- authentication signals ----
    for eid, line, device in all_logs:
        msg = line["message"].lower()
        if "radius" in msg and ("no response" in msg or "timeout" in msg):
            s.add("authentication_service", 0.45,
                  f"RADIUS timeout seen on {device} at {line['ts']}", [eid])
        if "radiusd" in msg and "bind" in msg and "failed" in msg:
            s.add("authentication_service", 0.25,
                  "RADIUS service failed to bind after certificate change", [eid])
        if "dot1x" in msg and ("fail" in msg or "unauthorized" in msg):
            s.add("authentication_service", 0.15,
                  f"802.1X failure on {device} at {line['ts']}", [eid])

    # ---- DHCP/DNS signals ----
    for eid, sc in scopes:
        if sc.get("exhausted"):
            s.add("dhcp_dns", 0.40, f"scope {sc.get('scope')} exhausted", [eid])
        elif (sc.get("utilisation_pct") or 0) >= 95:
            s.add("dhcp_dns", 0.15,
                  f"scope {sc.get('scope')} utilisation {sc.get('utilisation_pct')}%", [eid])
    for eid, rec in dns_bad:
        s.add("dhcp_dns", 0.20, f"DNS record {rec} does not resolve", [eid])
    for eid, line, _d in all_logs:
        msg = line["message"].lower()
        if "dhcpd" in msg and ("exhausted" in msg or "discovers dropped" in msg):
            s.add("dhcp_dns", 0.40 if "exhausted" in msg else 0.25,
                  f"DHCP server log: {line['message'][:80]}", [eid])
        if "dhcp" in msg and ("no response" in msg or "unreachable" in msg):
            if updown_crit >= 1:
                s.add("site_services", 0.20,
                      "DHCP relay unreachable while the WAN path was down: derived symptom", [eid])
            else:
                s.add("dhcp_dns", 0.25, "DHCP relay/server no response without WAN fault", [eid])

    # ---- congestion signal from logs ----
    for eid, line, _d in all_logs:
        if "qos" in line["message"].lower() and "drop" in line["message"].lower() \
                and updown_crit == 0:
            s.add("wan_congestion", 0.20, f"QoS drop log: {line['message'][:80]}", [eid])

    # ---- firewall signals ----
    if fw_deny >= 3 or fw_hits >= 10:
        s.add("firewall_policy", 0.45,
              f"{fw_deny} DENY flows ({fw_hits} hits) for the same tuple", [])

    # ---- change-correlation signals (L3/L4 differentiator) ----
    for eid, ch in changes:
        scope_txt = ",".join(ch["scope"]).upper()
        outcome = (ch.get("outcome") or "").lower()
        ids = [eid]
        if "RADIUS" in scope_txt or "AUTH" in scope_txt:
            if any(k in outcome for k in ("fail", "restart", "rollback")):
                s.add("authentication_service", 0.25,
                      f"change {ch['change_id']} touched the RADIUS service and its outcome was '{ch.get('outcome')}'", ids)
        if "FW" in scope_txt or "FIREWALL" in scope_txt:
            s.add("firewall_policy", 0.25,
                  f"firewall change {ch['change_id']} active in this window", ids)
        if any(k in scope_txt for k in ("CIR-", "BR-WEST", "BR-EAST")):
            s.add("provider_circuit", 0.20,
                  f"change {ch['change_id']} covers circuit/site scope in this window", ids)

    # keep only domains with a non-zero score
    s.scores = {d: v for d, v in s.scores.items() if v > 0}
    return s


def finalize(scores: DomainScores) -> dict:
    """Turn raw scores into the blueprint verdict fields."""
    ranked = scores.ranked()
    if not ranked or ranked[0][1] < LIMITS.confidence_unknown_floor:
        top, top_score = ("indeterminate", ranked[0][1] if ranked else 0.0)
        return {
            "fault_domain": "indeterminate",
            "confidence": round(top_score, 3),
            "alternatives": [],
            "split_evidence": False,
            "note": "Evidence does not support any fault domain confidently; "
                    "the agent will not guess.",
        }
    (top, t_score) = ranked[0]
    second_score = ranked[1][1] if len(ranked) > 1 else 0.0
    confidence = t_score / (t_score + second_score) if second_score > 0 else \
        min(0.90, 0.5 + 0.5 * t_score)
    margin = (t_score - second_score) / t_score if t_score else 0.0
    # split = a second domain with genuinely strong support, or a near tie
    split = (second_score > 0.40 and confidence < 0.65) or margin < LIMITS.confidence_split_margin

    alternatives = []
    for domain, score in ranked[1:4]:
        alternatives.append({
            "domain": domain,
            "score": score,
            "reasoning": " | ".join(dict.fromkeys(scores.reasons.get(domain, []))) or "supporting signals present",
            "supporting_evidence": scores.evidence.get(domain, []),
        })
    return {
        "fault_domain": top,
        "confidence": round(confidence, 3),
        "alternatives": alternatives,
        "split_evidence": bool(split),
        "note": ("Evidence is SPLIT between two fault domains; both are listed and "
                 "two verification workstreams are proposed." if split else
                 "One fault domain clearly leads on the evidence."),
    }
