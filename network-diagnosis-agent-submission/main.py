"""Network Diagnosis Assistant - local CLI.

Examples
--------
Diagnose with the requesting tier (L1/L2/L3/L4):

    python main.py diagnose "BR-EAST lost the data centre around 10:02" --tier L1 --site BR-EAST
    python main.py diagnose "VLAN 120 fails 802.1X authentication on BR-EAST-SW-02 port Gi1/0/24 since 10:05" --tier L3
    python main.py diagnose "BR-EAST clients get no DHCP leases; also saw an uplink bounce around 11:30" --tier L4

Run the three built-in demo scenarios:
    python main.py demo

Check your environment before a demo:
    python main.py selftest
"""
from __future__ import annotations

import argparse
import json
import os
import sys
import uuid
from datetime import datetime

from app.config import SETTINGS, ConfigError
from app.safety import SafetyViolation
from app.agent import NetworkDiagnosisAgent, AmbiguousIncident
from app.llm import OpenAIClient, LLMError
from retrieval.playbook_store import PlaybookStore

DEMO_SCENARIOS = [
    {"name": "A - branch loses the data centre (provider circuit)",
     "text": "Branch BR-EAST users cannot reach the data centre. Started around "
             "10:02. We saw uplink messages on BR-EAST-RTR-01 Gi0/0/1 and an OSPF "
             "neighbour went down at the same minute.",
     "tier": "L1", "site": "BR-EAST"},
    {"name": "B - VLAN fails 802.1X authentication (change-correlated)",
     "text": "VLAN 120 authentication is failing on BR-EAST-SW-02 port Gi1/0/24 "
             "since 10:05; ports stay unauthorized. RADIUS timeouts seen.",
     "tier": "L3", "site": "BR-EAST"},
    {"name": "C - split evidence (DHCP scope vs WAN circuit)",
     "text": "BR-EAST clients get no DHCP leases since around 11:30. Logs also "
             "show the uplink Gi0/0/1 bounced at 11:29. Is this DHCP or the circuit?",
     "tier": "L4", "site": "BR-EAST"},
]


def _build_agent(with_llm: bool):
    store = PlaybookStore().load()
    llm = OpenAIClient() if with_llm else None
    return NetworkDiagnosisAgent(llm=llm, store=store)


def _print_result(result, transcript_path: str | None = None) -> None:
    payload = result.model_dump() if hasattr(result, "model_dump") else result
    print("\n" + "=" * 74)
    print(f"RUN {payload['run_id']}  |  playbook {payload['playbook_id']}  |  "
          f"tier {payload['escalation']['tier']}  |  severity {payload['escalation']['packet']['severity']}")
    print("=" * 74)
    print(f"FAULT DOMAIN : {payload['fault_domain']}  (confidence {payload['confidence']})")
    if payload["split_evidence"]:
        alts = ", ".join(a["domain"] for a in payload["alternatives"][:2])
        print(f"SPLIT EVIDENCE: yes - competing domains: {alts}")
    print(f"AFFECTED PATH: " + " -> ".join(h["device"] for h in payload["affected_path"][:4]))
    print(f"TIMELINE     : {len(payload['correlated_timeline'])} correlated events")
    for ev in payload["correlated_timeline"][:6]:
        print(f"   {ev['ts']}  [{ev['severity']:>8}] {ev['device']}: {ev['event'][:72]}")
    if payload["change_references"]:
        for ch in payload["change_references"]:
            print(f"CHANGE       : {ch['change_id']} {ch['title']} ({ch['window_start']}..{ch['window_end']})")
    print("NEXT CHECKS  :")
    for check in payload["next_checks"][:6]:
        print(f"   [{check['tier_min']}] {check['device']}: {check['command']}")
        print(f"        why: {check['purpose']}")
    esc = payload["escalation"]
    print(f"ESCALATION   : {esc['escalate_to']} ({esc['tier']}) - {esc['packet']['severity']}")
    if payload["architect_insights"]:
        print("ARCHITECT INSIGHTS (L4):")
        for ins in payload["architect_insights"]:
            print(f"   - {ins['finding']}: {ins['recommendation']}")
    print("-" * 74)
    print(f"NARRATIVE ({payload['narrative_mode']}):")
    print(payload["narrative"])
    print("-" * 74)
    print("EVIDENCE     :")
    for ref in payload["evidence_references"]:
        print(f"   {ref['id']} {ref['tool']} args={ref['arguments']}")
    print("DISCLAIMERS  : " + " | ".join(payload["disclaimers"]))
    if transcript_path:
        with open(transcript_path, "w", encoding="utf-8") as fh:
            json.dump(payload, fh, indent=2)
        print(f"transcript saved -> {transcript_path}")


def cmd_diagnose(args) -> int:
    agent = _build_agent(with_llm=True)
    result = agent.run(args.text, requester_tier=args.tier,
                       site_scope=args.site,
                       allowed_sites=None)
    out_dir = os.path.join(os.path.dirname(__file__), "demo", "transcripts")
    os.makedirs(out_dir, exist_ok=True)
    path = os.path.join(out_dir, f"run-{result.run_id}.json")
    _print_result(result, path)
    return 0


def cmd_demo(args) -> int:
    agent = _build_agent(with_llm=True)
    out_dir = os.path.join(os.path.dirname(__file__), "demo", "transcripts")
    os.makedirs(out_dir, exist_ok=True)
    failures = 0
    for scenario in DEMO_SCENARIOS:
        print(f"\n>>> SCENARIO {scenario['name']}  (tier {scenario['tier']})")
        try:
            result = agent.run(scenario["text"], requester_tier=scenario["tier"],
                               site_scope=scenario["site"])
            stamp = datetime.now().strftime("%H%M%S")
            path = os.path.join(out_dir, f"demo-{scenario['name'][0]}-{stamp}.json")
            _print_result(result, path)
        except (SafetyViolation, ConfigError, LLMError) as exc:
            failures += 1
            print(f"   SCENARIO FAILED: {exc}")
    return 1 if failures else 0


def cmd_selftest(args) -> int:
    checks = []
    checks.append(("python imports", True, "all modules import cleanly"))
    key_present = bool(SETTINGS.api_key) and SETTINGS.api_key not in {
        "", "your_assigned_api_key"}
    checks.append(("OPENAI_API_KEY set", key_present,
                   "organizer key found in .env" if key_present else
                   "copy .env.example to .env and paste your assigned key"))
    store = PlaybookStore().load()
    checks.append(("playbooks loaded", len(store.playbooks) >= 5,
                   f"{len(store.playbooks)} playbooks, "
                   f"{len(store.index.chunks)} indexed sections"))
    agent = NetworkDiagnosisAgent(llm=None, store=store)
    try:
        result = agent.run(DEMO_SCENARIOS[0]["text"], requester_tier="L1",
                           site_scope="BR-EAST")
        ok = result.fault_domain == "provider_circuit"
        checks.append(("deterministic core dry-run", ok,
                       f"fault_domain={result.fault_domain} "
                       f"confidence={result.confidence}"))
    except Exception as exc:  # noqa: BLE001
        checks.append(("deterministic core dry-run", False, str(exc)))
    print("\nSELFTEST")
    all_ok = True
    for name, ok, detail in checks:
        print(f"  [{'PASS' if ok else 'FAIL'}] {name}: {detail}")
        all_ok = all_ok and ok
    print("  RESULT:", "ready (model calls need the key, everything else verified)"
          if all_ok else "fix the FAIL items above")
    return 0 if all_ok else 1


def main(argv=None) -> int:
    parser = argparse.ArgumentParser(description=__doc__,
                                     formatter_class=argparse.RawDescriptionHelpFormatter)
    sub = parser.add_subparsers(dest="cmd", required=True)

    p_diag = sub.add_parser("diagnose", help="diagnose one incident report")
    p_diag.add_argument("text", help="incident report text")
    p_diag.add_argument("--tier", default="L1", choices=["L1", "L2", "L3", "L4"],
                        help="requesting engineer tier (default L1)")
    p_diag.add_argument("--site", default=None, help="site scope, e.g. BR-EAST")
    p_diag.set_defaults(func=cmd_diagnose)

    p_demo = sub.add_parser("demo", help="run the built-in demo scenarios")
    p_demo.set_defaults(func=cmd_demo)

    p_self = sub.add_parser("selftest", help="verify environment and core engine")
    p_self.set_defaults(func=cmd_selftest)

    args = parser.parse_args(argv)
    try:
        return args.func(args)
    except SafetyViolation as exc:
        print(f"SAFETY: {exc}", file=sys.stderr)
        return 2
    except AmbiguousIncident as exc:
        print(f"NEED MORE INFO: {exc}", file=sys.stderr)
        return 5
    except ConfigError as exc:
        print(f"CONFIG: {exc}", file=sys.stderr)
        return 3
    except LLMError as exc:
        print(f"MODEL: {exc} - if this is a rate limit, wait a moment and retry; "
              "the demo fallback is the recorded transcripts in demo/transcripts/",
              file=sys.stderr)
        return 4


if __name__ == "__main__":
    raise SystemExit(main())
