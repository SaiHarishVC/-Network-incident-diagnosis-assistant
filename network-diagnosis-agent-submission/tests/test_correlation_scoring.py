"""Correlation + scoring engine tests: the deterministic brain."""
from datetime import datetime

from engine.correlation import extract_events, correlate, Event
from engine.scoring import score_domains, finalize
from app.planner import extract_context, Planner, resolve_variables, materialise_plan
from tools.registry import ToolRegistry

TEXT_A = ("Branch BR-EAST users cannot reach the data centre. Started around 10:02. "
          "We saw uplink messages on BR-EAST-RTR-01 Gi0/0/1 and an OSPF neighbour "
          "went down at the same minute.")
TEXT_B = ("VLAN 120 authentication is failing on BR-EAST-SW-02 port Gi1/0/24 since "
          "10:05; ports stay unauthorized. RADIUS timeouts seen.")
TEXT_C = ("BR-EAST clients get no DHCP leases since around 11:30. Logs also show "
          "the uplink Gi0/0/1 bounced at 11:29. Is this DHCP or the circuit?")
TEXT_D = ("BR-WEST WAN feels slow since 11:45, packet loss on VoIP. Interface is up, "
          "no down events.")


def run_world(store, text, site):
    ctx = extract_context(text, site)
    reg = ToolRegistry(run_id="enginetest")
    plan = Planner(store, None).plan(text, ctx, reg)
    pack = [reg.call(c["tool"], c["arguments"]) for c in plan["tool_calls"]]
    return ctx, pack


def _execute_plan_calls(plan_calls, reg):
    return [reg.call(c["tool"], c["arguments"]) for c in plan_calls]


def test_scenario_a_scores_provider_circuit(store):
    ctx, pack = run_world(store, TEXT_A, "BR-EAST")
    s = score_domains(pack, ctx["window"])
    v = finalize(s)
    assert v["fault_domain"] == "provider_circuit"
    assert v["confidence"] >= 0.7
    assert v["split_evidence"] is False
    # routing present but clearly secondary
    alt_domains = [a["domain"] for a in v["alternatives"]]
    assert "routing_adjacency" in alt_domains


def test_scenario_b_scores_authentication_with_change(store):
    ctx, pack = run_world(store, TEXT_B, "BR-EAST")
    s = score_domains(pack, ctx["window"])
    v = finalize(s)
    assert v["fault_domain"] == "authentication_service"
    assert v["confidence"] >= 0.7
    # change correlation evidence actually retrieved
    changes = [ev for ev in pack if ev["tool"] == "get_recent_changes" and ev["ok"]]
    assert any(ch["change_id"] == "CHG-2041"
               for ev in changes for ch in ev["result"]["changes"])


def test_scenario_c_flags_split_evidence(store):
    ctx, pack = run_world(store, TEXT_C, "BR-EAST")
    s = score_domains(pack, ctx["window"])
    v = finalize(s)
    assert v["split_evidence"] is True
    domains = {v["fault_domain"]} | {a["domain"] for a in v["alternatives"][:2]}
    assert {"provider_circuit", "dhcp_dns"} <= domains
    assert "SPLIT" in v["note"].upper()


def test_scenario_d_scores_wan_congestion(store):
    ctx, pack = run_world(store, TEXT_D, "BR-WEST")
    s = score_domains(pack, ctx["window"])
    v = finalize(s)
    assert v["fault_domain"] == "wan_congestion"


def test_no_evidence_yields_indeterminate_not_a_guess():
    from engine.scoring import DomainScores
    v = finalize(DomainScores())
    assert v["fault_domain"] == "indeterminate"
    assert "not guess" in v["note"]


def test_correlation_clusters_flap_and_ospf_within_120s(store):
    ctx, pack = run_world(store, TEXT_A, "BR-EAST")
    events = extract_events(pack, ctx["window"])
    clusters = correlate(events, 120)
    # the 10:02 flap + OSPF drop must sit in ONE cluster with >= 3 events
    big = max(clusters, key=lambda c: len(c["events"]))
    assert len(big["events"]) >= 3
    assert any("changed state to DOWN" in e.event for e in big["events"])
    assert any("OSPF" in e.event for e in big["events"])


def test_events_outside_window_excluded(store):
    ctx, pack = run_world(store, TEXT_A, "BR-EAST")   # window ~09:17-10:47
    events = extract_events(pack, ctx["window"])
    assert all(ctx["window"][0] <= e.ts <= ctx["window"][1] for e in events)
    # the 11:29 scenario-C flap must NOT be in this window
    assert all(e.ts.hour != 11 for e in events)


def test_change_events_join_the_timeline(store):
    ctx, pack = run_world(store, TEXT_B, "BR-EAST")
    events = extract_events(pack, ctx["window"])
    assert any(e.kind == "change" and "CHG-2041" in e.event for e in events)


def test_topology_connectivity_uses_provider_nodes():
    from engine.correlation import _topology_connected
    assert _topology_connected("BR-EAST-RTR-01", "DC-CORE-01")     # via circuit
    assert _topology_connected("BR-EAST-RTR-01", "BR-EAST-SW-01")
    assert not _topology_connected("BR-WEST-SW-01", "BR-EAST-SW-02", max_hops=2)
