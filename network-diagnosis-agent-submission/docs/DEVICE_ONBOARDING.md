# Device & Project Onboarding Guide

How the Network Incident Diagnosis Assistant is onboarded to **any project's** real
network — its own switches, routers, access points, firewalls, servers — and how the
agent itself is onboarded to a project and to Microsoft Foundry, while remaining
fully runnable locally on the VM.

---

## 1. The design principle: 7 tools are the contract

The agent never talks to devices directly. It knows exactly 7 read-only tools
(`tools/registry.py` ALLOWLIST). Whatever network a project owns, the answer to
"how does it work on other devices" is always the same:

> **Swap the data layer, keep the brain.** An adapter implements the same 7
> functions against the project's real sources. The planner, playbook engine,
> correlation window, scoring, safety layer, output contract and all 65 tests
> remain untouched.

| Tool (fixed contract) | Hackathon build (synthetic) | Real-project source | Device families it covers |
|---|---|---|---|
| `get_topology(site)` | `tools/synthetic_data.py` | NetBox / ACI source of truth, or CDP+LLDP neighbour scrape | every site: cores, branch routers, access switches, WLCs, firewalls |
| `get_device_logs(device, range, filter)` | synthetic JSONL | syslog collector query (RFC 5424); fallback SSH `show logging` | Cisco IOS/IOS-XE/NX-OS, Aruba/AOS, Juniper Junos, WLCs & APs (EAPoL/association), servers |
| `get_interface_stats(device, interface)` | counters dict | SSH `show interfaces` counters; optional SNMP IF-MIB (CRC/errors/flaps/optical dBm) | switch/router ports, WAN uplinks, WLC ports |
| `get_routing_state(device)` | routes/peers dict | `show ip route`, `show ip ospf neighbor`, `show ip bgp summary`; or NETCONF/RESTCONF GET | L3 devices: branch routers, cores, WAN edges |
| `get_firewall_logs(src, dst, range)` | synthetic denies | PAN-OS REST (read token), FortiGate REST, firewall syslog deny stream | Palo Alto, Fortinet, Cisco FTD/ASA, Check Point |
| `get_dhcp_dns_status(site)` | scopes dict | Infoblox WAPI, Windows DHCP mgmt, relay `show ip dhcp binding`, DNS monitor | DHCP/DNS servers and relay devices |
| `get_recent_changes(scope, range)` | CHG list | ServiceNow/Jira change feed, NetBox changelog, config-backup diffs (Oxidized) | ITSM + source of truth (the L3/L4 differentiator) |

Every tool response already carries a `data_source` label (e.g.
`"synthetic-topology-db"`). Adapters set their own label, so every evidence
reference in a live run states **where the evidence came from** — auditors can
see `netbox-dcim`, `syslog-collector`, `panos-rest-api` per claim.

## 2. What changes per project vs. what never changes

```
per project (swappable)                identical for every project (untouched)
+--------------------------------+     +-----------------------------------+
| tools/synthetic_data.py        |     | app/planner.py    (LLM plans)     |
|   -> tools/adapters/*.py       | --> | engine/correlation.py (±120s)     |
| onboarding/<proj>-sources.yaml |     | engine/scoring.py   (verdicts)    |
| .env (key, tier, scope)        |     | app/safety.py     (guardrails)    |
| knowledge/playbooks/*.yaml     |     | output JSON contract (17 fields)  |
+--------------------------------+     +-----------------------------------+
```

Playbooks are YAML, not code: a project can add its own playbook (e.g. a
site-specific SD-WAN check) without touching the agent.

## 3. Device onboarding in 5 steps (per project)

**Step 1 — Inventory.** Copy `onboarding/device-sources.example.yaml` to
`onboarding/<project>-sources.yaml`. Fill sites, devices, roles, families and
management channels. This file is the agent's view of the world — the planner may
only reference devices listed in it.

**Step 2 — Read-only credentials.** Provide *names only* in the YAML; secrets go
into env vars or the project vault:

- SSH: AAA user at **privilege 1**, command authorisation (TACACS+) restricted to
  `show`-class commands.
- SNMPv3: authPriv, read-only view.
- Firewall APIs: read-only API role (e.g. PAN-OS `thlog`-grade).
- DHCP/DNS: read-only WAPI/management group.
- ITSM: read-only `change_query` role.

The agent never holds write credentials anywhere — enforced by the same
read-only command allow-list/deny-regex already in `tools/registry.py` and the
`NextCheck` validator (`show/ping/traceroute/test/get/display/review/document`
prefixes only).

**Step 3 — Observability plumbing.**

- Forward device syslog to the collector (this is where `get_device_logs` reads).
- Allow read-only polling/SSH from the agent host to management interfaces.
- **NTP-sync every device.** Cross-device correlation clusters events within a
  ±120-second window — drifted clocks would fake or hide causal pairs (the
  uplink-flap→OSPF-DOWN pairing in scenario A is the worked example).

**Step 4 — Adapter implementation.** Implement the 7 functions in
`tools/adapters/` against the bindings in the YAML. Each adapter must:

- return the **same JSON shapes** the synthetic layer returns today (the tests
  assert those shapes),
- raise the same `ToolInputError` on unknown device/site/interface,
- issue only the mapped read commands at devices,
- stamp `data_source` with its own label.

The registry keeps its trust boundary unchanged: allow-list, forbidden argument
substrings (`;`, `|`, `` ` ``, `$(`, ...), 10-call budget, JSONL audit per run.

**Step 5 — Validation gate.** Onboard only when all pass:

1. `python main.py selftest` — same safety/config gates as the hackathon build.
2. `python -m pytest tests -q` — 65 tests green.
3. One live read-only query per adapter (e.g. `get_topology("BR-EAST")` through
   NetBox) with correct results.
4. Evidence `data_source` labels show the real adapters.
5. Clock audit: no device drifts beyond seconds.

## 4. Device-family notes (what each family contributes)

- **Branch routers (IOS/IOS-XE)**: WAN uplink counters + flaps, OSPF/BGP state,
  syslog. Primary actor for PB-001 (branch loses data centre) and PB-002 (WAN
  packet loss).
- **Access switches (IOS/Catalyst, Aruba)**: per-port counters, `dot1x` state,
  EAPOL failure logs, assigned/auth-fail VLAN. Primary actor for PB-003
  (VLAN auth failure) — the `assigned_vlan: unauth (VLAN 9)` counter already in
  the synthetic layer is exactly what real switches expose.
- **Access points / WLC**: APs are reached **through** the WLC (CAPWAP): join
  state, RADIUS EAP timeouts on the WLC, per-SSID logs. The agent sees them as
  inventory entries with `family: wlc_managed_ap`.
- **Firewalls (Palo Alto/Fortinet/FTD)**: deny-log streams by src/dst/time.
  Primary actor for PB-005 (firewall block) — the agent reads policy *effects*
  from logs, never policy configs, keeping it read-only.
- **DHCP/DNS servers (Infoblox/Windows)**: scope utilisation, lease stats, DNS
  service state. Drives PB-004 and the split-evidence scenario C.
- **RADIUS/AAA servers**: cert/binding errors, service restarts. Feeds PB-003's
  `authentication_service` verdict — plus `get_recent_changes` correlation
  (CHG-2041-style change records in the window).

## 5. Agent onboarding to a project

The agent is onboarded per project with **configuration, not code changes**:

1. `.env` per project: `OPENAI_API_KEY`, `OPENAI_MODEL`, `DEFAULT_TIER`,
   `AUDIT_DIR`, `DEMO_DAY`-equivalent window handling for live time.
2. `onboarding/<project>-sources.yaml` (Section 3).
3. `knowledge/playbooks/` additions if the project has site-specific checks.
4. `site_scope` from the REST request (`POST /diagnose {site_scope}`) enforces
   which of the project's sites the requester may see — this replaces RBAC on
   the Foundry side (organisers confirmed RBAC is not applicable because the
   solution runs locally).

## 6. Onboarding the agent to Microsoft Foundry

Organisers' direction: *develop on the VM, the solution must work locally,
Foundry agent templates make it deployment-ready, participants create the
agents that run on Foundry.*

The package ships both artifacts in `onboarding/`:

- **`network-diagnosis-openapi.json`** — generated directly from the FastAPI
  app (`server.py`). It describes `GET /health` and `POST /diagnose`
  (`incident_text`, `requester_tier` L1-L4, optional `site_scope`). Foundry
  consumes it as a custom **OpenAPI tool**.
- **`foundry-agent-template.json`** — the agent template: display name,
  wrapper instructions (collect incident → call `/health` then `/diagnose` →
  present the JSON contract faithfully, never invent evidence, read-only
  statement), model reference from env, the OpenAPI tool binding
  (`NETWORK_AGENT_API_URL`), local-first and Foundry deployment step lists, and
  the capability/safety contract.

Sequence: start `uvicorn server:app --port 8088` on the VM → create the agent in
Foundry from the template → bind the tool to the VM's URL → smoke test with the
demo script from DEPLOY.md. The backend keeps its own key and safety stack; the
Foundry agent is only the conversation front door. The internal planner/narrator
system prompts are deliberately **not** exposed in the template — all guarantees
are enforced server-side regardless of the wrapper model's behaviour.

## 7. Worked example: onboarding "Project-X"

```yaml
# onboarding/project-x-sources.yaml (abridged)
project: { name: "PROJECT-X", agent_mode: "read_only" }
sites:
  - { name: "BR-EAST", type: "branch", wan_circuit: "CIR-4471" }
devices:
  - { name: "BR-EAST-RTR-01", site: "BR-EAST", role: "branch router",
      family: "cisco_ios_xe", mgmt: ["ssh_cli", "snmp_v3"] }
  - { name: "BR-EAST-AP-POOL", site: "BR-EAST", role: "wifi access points",
      family: "wlc_managed_ap", mgmt: ["wlc_ssh_cli"] }
source_bindings:
  get_topology:      { adapter: "netbox_source_of_truth", endpoint: "https://netbox.corp/api/dcim/" }
  get_device_logs:   { adapter: "syslog_collector", endpoint: "https://syslog.corp/query" }
  get_firewall_logs: { adapter: "panos_rest_api", endpoint: "https://dc-fw-01.corp/api/" }
credentials:
  ssh_cli: { ref: "VAULT::network-agent/ssh-readonly" }
safety:   { mode: read_only }
```

Run the Section 3 validation gate → the agent now diagnoses Project-X incidents
with evidence labelled `netbox-dcim`, `syslog-collector`, `panos-rest-api` —
same verdicts, same honesty flags, same audit trail.

## 8. Safety and governance when onboarded to real devices

- **Read-only at every layer**: no write tool exists; adapters may issue only
  mapped read commands; AAA priv-1 + TACACS+ authorisation is the device-side
  backstop; the deny-regex blocks config/reload/copy/debug-style commands even
  if a model drifts.
- **Auditability**: every tool call is appended to `audit/run-<run_id>.jsonl`;
  every claim in the answer traces to an evidence reference (E-N).
- **Access control**: site scope per request (replaces Foundry RBAC), device
  inventory is the planner's boundary.
- **Human approval**: escalation packets carry
  `requires_human_approval=true`; next_checks are show/ping/test-grade only.
- **Secrets**: env/vault references only, never in YAML, never in git.
