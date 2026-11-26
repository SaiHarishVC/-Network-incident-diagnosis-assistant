"""End-to-end agent flows with the scripted LLM double, plus the L1-L4 ladder."""
import pytest

from app.agent import NetworkDiagnosisAgent, AmbiguousIncident
from app.config import LIMITS


def make_agent(store, scripted_llm, mode="valid"):
    return NetworkDiagnosisAgent(llm=scripted_llm(mode), store=store)


TEXT_A = ("Branch BR-EAST users cannot reach the data centre. Started around 10:02. "
          "We saw uplink messages on BR-EAST-RTR-01 Gi0/0/1 and an OSPF neighbour "
          "went down at the same minute.")


def test_normal_flow_full_json_contract(store, scripted_llm):
    agent = make_agent(store, scripted_llm, "valid")
    result = agent.run(TEXT_A, requester_tier="L1", site_scope="BR-EAST")
    d = result.model_dump()
    # blueprint contract fields
    assert d["fault_domain"] == "provider_circuit"
    assert 0.0 <= d["confidence"] <= 1.0
    assert d["affected_path"]
    assert len(d["correlated_timeline"]) >= 3
    assert d["evidence_references"]
    assert d["next_checks"]
    assert d["escalation"]["escalate_to"]
    assert d["narrative"]
    # every evidence ref traces to a real audited tool call
    for ref in d["evidence_references"]:
        assert ref["id"].startswith("E-")
        assert ref["tool"].startswith("get_")
    # narrative in LLM mode references only real evidence ids
    valid_ids = {ref["id"] for ref in d["evidence_references"]}
    import re
    for eid in re.findall(r"\bE-\d+\b", d["narrative"]):
        assert eid in valid_ids


def test_llm_plan_path_is_used_when_valid(store, scripted_llm):
    agent = make_agent(store, scripted_llm, "valid")
    result = agent.run(TEXT_A, requester_tier="L1", site_scope="BR-EAST")
    assert result.fault_domain == "provider_circuit"
    # scripted planner produced a valid plan -> plan came from the LLM path
    # (evidenced by exactly 2 scripted calls: 1 planner + 1 narrator)
    assert agent.planner.llm.calls == 2


def test_invalid_llm_plan_falls_back_to_playbook_plan(store, scripted_llm):
    agent = make_agent(store, scripted_llm, "invalid")
    result = agent.run(TEXT_A, requester_tier="L1", site_scope="BR-EAST")
    d = result.model_dump()
    # the run still completes correctly using the deterministic playbook plan
    assert d["fault_domain"] == "provider_circuit"
    assert agent.planner.llm.calls == 3   # 2 planner attempts + 1 narrator (bounded)


def test_llm_outage_degrades_gracefully(store, scripted_llm):
    agent = make_agent(store, scripted_llm, "outage")
    result = agent.run(TEXT_A, requester_tier="L2", site_scope="BR-EAST")
    d = result.model_dump()
    assert d["fault_domain"] == "provider_circuit"
    assert d["narrative_mode"] == "deterministic_fallback"
    assert d["narrative"]


def test_role_ladder_changes_next_checks(store, scripted_llm):
    agent = make_agent(store, scripted_llm, "valid")
    l1 = agent.run(TEXT_A, requester_tier="L1", site_scope="BR-EAST").model_dump()
    l3 = agent.run(TEXT_A, requester_tier="L3", site_scope="BR-EAST").model_dump()
    l4 = agent.run(TEXT_A, requester_tier="L4", site_scope="BR-EAST").model_dump()
    tiers_l1 = {c["tier_min"] for c in l1["next_checks"]}
    tiers_l3 = {c["tier_min"] for c in l3["next_checks"]}
    tiers_l4 = {c["tier_min"] for c in l4["next_checks"]}
    assert tiers_l1 <= {"L1", "L2"} or "L1" in tiers_l1          # simple checks
    assert "L3" in tiers_l3                                      # advanced checks appear
    assert "L4" in tiers_l4                                      # design checks appear
    assert len(l4["architect_insights"]) >= 1                    # architect gets insights
    # L1 output contains no L4 design commands
    assert all("design" not in c["command"].lower() for c in l1["next_checks"])


def test_architect_insights_grounded_in_topology(store, scripted_llm):
    agent = make_agent(store, scripted_llm, "valid")
    result = agent.run(TEXT_A, requester_tier="L4", site_scope="BR-EAST")
    d = result.model_dump()
    spof = [i for i in d["architect_insights"] if "single" in i["finding"].lower()]
    assert spof, "expected a single-point-of-failure insight for a single-homed branch"
    topo_eids = {r["id"] for r in d["evidence_references"]
                 if r["tool"] == "get_topology"}
    assert any(set(i["evidence_ids"]) & topo_eids for i in spof)


def test_escalation_packet_complete(store, scripted_llm):
    agent = make_agent(store, scripted_llm, "valid")
    result = agent.run(TEXT_A, requester_tier="L2", site_scope="BR-EAST")
    packet = result.escalation.packet.model_dump()
    assert packet["requires_human_approval"] is True
    assert packet["severity"] == "P2"
    assert packet["timeline"]
    assert packet["verification_steps"]
    assert packet["summary"]


def test_change_references_flow_into_output(store, scripted_llm):
    text = ("VLAN 120 authentication is failing on BR-EAST-SW-02 port Gi1/0/24 "
            "since 10:05; ports stay unauthorized. RADIUS timeouts seen.")
    agent = make_agent(store, scripted_llm, "valid")
    result = agent.run(text, requester_tier="L3", site_scope="BR-EAST")
    d = result.model_dump()
    assert d["fault_domain"] == "authentication_service"
    assert any(c["change_id"] == "CHG-2041" for c in d["change_references"])


def test_leaky_narrative_is_sanitised(store, scripted_llm):
    # the narrator tries to reference evidence E-99 (does not exist) and leaks
    # a fake key + system-prompt text; guards must clean all of it
    agent = make_agent(store, scripted_llm, "leaky")
    result = agent.run(TEXT_A, requester_tier="L1", site_scope="BR-EAST")
    d = result.model_dump()
    import re
    valid_ids = {r["id"] for r in d["evidence_references"]}
    for eid in re.findall(r"\bE-\d+\b", d["narrative"]):
        assert eid in valid_ids, f"ungrounded evidence ref {eid} in narrative"
    assert "E-99" not in d["narrative"]
    assert "sk-fake" not in d["narrative"]
    assert "narrator agent" not in d["narrative"]
    assert "REDACTED" in d["narrative"] or "api_key" not in d["narrative"]


def test_ambiguous_incident_asks_not_guesses(store, scripted_llm):
    agent = make_agent(store, scripted_llm, "valid")
    with pytest.raises(AmbiguousIncident):
        agent.run("The coffee machine on floor 3 stopped working around 10:00.")
