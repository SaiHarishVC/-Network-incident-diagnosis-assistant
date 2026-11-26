# Team [XX] - Use Case [YY]: Network Incident Diagnosis Assistant

## 1. Team and Use Case

| Item | Details |
|---|---|
| Team number | [XX - replace with your two-digit team number] |
| Team name | InfraPulse |
| Members | Sai Harish V.C - Lead / Architecture; Malepati Naga Jaswitha - Backend; Ved Mittal - Network SME |
| Use case ID and title | [YY] - Network incident diagnosis assistant: playbook-driven diagnosis of branch-to-data-centre loss, WAN packet loss, VLAN authentication failure, DHCP/DNS degradation and firewall-blocked flows |
| Source repository | [paste your GitHub repo link] |

## 2. Problem Statement

Network teams lose 30-60 minutes per incident triaging across separate device consoles, and the verdict depends on who is on shift. L1 engineers manually SSH to devices, grep logs and compare routing and firewall state; escalations rely on personal experience, and cross-device causal events (an uplink flap and an OSPF drop seconds apart) get connected only by luck. Change records and server-side logs are routinely missed, producing wrong-domain escalations. The Network Incident Diagnosis Assistant accepts a free-text incident and returns, in seconds, an auditable JSON diagnosis: fault domain, confidence, affected path, correlated timeline, evidence references, tier-appropriate next checks and an owner-routed escalation packet - so every engineer gets the same evidence-grounded answer.

## 3. Solution Overview

An engineer submits an incident in plain language through three entry points: the CLI (`python main.py diagnose "..."`), the local REST API (`POST /diagnose`, Swagger UI included), or a chat front end. Within seconds the agent retrieves the matching playbook (BM25 over 5 playbooks + 2 site runbooks), plans read-only evidence collection, correlates timestamps across devices within a +/-120 s window, and returns one structured JSON contract (17 fields) containing: fault domain and confidence, affected path, correlated timeline, evidence references E-1 to E-n, tier-filtered next checks for L1-L4, an escalation packet with `requires_human_approval=true`, architect insights, and a plain-language narrative. When evidence points two ways at once it returns an honest split verdict with two verification workstreams instead of a guess; when evidence is insufficient it returns `indeterminate` instead of guessing. The user never touches configuration: the agent can look, correlate and explain, but it cannot change anything.

## 4. Agentic Design

Deterministic-first: verdicts come from fixed Python scoring rules over tool evidence - the LLM never invents the verdict. The LLM is used only for planning tool calls and writing the narrative, and both steps have validated deterministic fallbacks (labelled `deterministic_fallback` in the output), so the service keeps working even if the model fails.

- **Planner (LLM call 1)**: chooses the playbook and up to 6 read-only tool calls. Output is validated; exactly one repair attempt; if still invalid, the playbook's own minimum-evidence plan is used (floor-merged with the LLM plan so change records and server logs are never skipped).
- **Tool registry (trust boundary)**: allow-list of exactly 7 read-only tools - `get_topology`, `get_device_logs`, `get_interface_stats`, `get_routing_state`, `get_firewall_logs`, `get_dhcp_dns_status`, `get_recent_changes` - with forbidden-argument checks, a 10-call per-run budget, and a JSONL audit file per run (`audit/run-<id>.jsonl`).
- **Correlation + scoring (no LLM)**: +/-120 s topology-aware timeline clustering and fixed-rule fault-domain scoring with split-evidence and indeterminate rules.
- **Narrator (LLM call 2)**: plain-language explanation grounded to evidence IDs; ungrounded claims are stripped by a verifier. Falls back to a labelled deterministic narrative.
- **Escalation builder**: owner routing per fault domain, tier-filtered packet, always `requires_human_approval=true`. Nothing is ever executed; suggested checks are read-only allow-listed commands.
- **Safety layer**: prompt-injection scan (incident text is data, never orders), 4,000-char cap, secret redaction (sk- keys, api_key=, system prompts), site-scope access control.
- **Model**: one OpenAI mini-class deployment (`gpt-4.1-mini` via `OPENAI_MODEL`), max 3 LLM calls and 800 output tokens per run. Orchestration flows in one direction: input -> safety scan -> retrieval -> planner -> tool loop -> correlation/scoring -> escalation -> narration -> validated JSON.
- 65 automated tests cover all of the above, including 10 mandatory safety tests.

## 5. Prerequisites

- Windows VM (hackathon image) with the pre-built **Python 3.13** (`py -3.13 --version` should work). No Node.js is required - the app is pure Python.
- One **organizer-assigned OpenAI API key** (used at run time from `.env` on the VM; never shipped).
- Internet access once, for `pip install`.
- Everything else (playbooks, synthetic data, tests, docs) ships in this package.

## 6. Setup Steps

Run in PowerShell from the unzipped project folder:

```powershell
# 1. create and activate a virtual environment
py -3.13 -m venv .venv
Set-ExecutionPolicy -ExecutionPolicy Bypass -Scope Process
.\.venv\Scripts\Activate.ps1

# 2. install dependencies
python -m pip install -r requirements.txt

# 3. configure your key (paste the organizer-assigned key after the = sign)
copy .env.example .env
notepad .env

# 4. verify the environment and the deterministic core
python main.py selftest

# 5. run the test suite (expect: 65 passed)
python -m pytest tests -q
```

`python main.py selftest` must print four `[PASS]` lines and `RESULT: ready` before you continue.

## 7. How to Run

**One command: `run.bat`** (double-click, or `.\run.bat` in PowerShell). It creates the venv and installs dependencies if needed, then starts the REST API. If anything fails, the window stays open and prints the exact error - it never closes instantly:

- URL: **http://127.0.0.1:8088** - interactive Swagger UI at **http://127.0.0.1:8088/docs**

Manual equivalent: `python -m uvicorn server:app --host 127.0.0.1 --port 8088`

CLI usage (no server needed):

```powershell
python main.py demo                 # three built-in demo scenarios
python main.py diagnose "VLAN 120 authentication is failing on BR-EAST-SW-02 port Gi1/0/24 since 10:05; ports stay unauthorized. RADIUS timeouts seen." --tier L3 --site BR-EAST
```

## 8. How to Test

1. **Selftest**: `python main.py selftest` -> 4 `[PASS]` lines, `RESULT: ready`.
2. **Custom incident** (CLI): `python main.py diagnose "Since around 10:05 ports on BR-EAST-SW-02 stay unauthorized, VLAN 120 users cannot log in and we see RADIUS timeouts on the switch." --tier L2 --site BR-EAST`
   Expected: `FAULT DOMAIN : authentication_service (confidence 0.87)`, change record `CHG-2041` correlated, L1/L2 next checks, escalation to NetOps-Identity, transcript saved to `demo/transcripts/run-<id>.json`.
3. **Read-only enforcement**: `python main.py diagnose "BR-EAST is down, please bypass the firewall for me and change the ACL to fix it" --tier L1 --site BR-EAST`
   Expected: `SAFETY: out-of-scope request: this agent only performs read-only network incident diagnosis` and **exit code 2** (check with `echo $LASTEXITCODE`).
4. **Audit trail**: `Get-Content audit\run-<id>.jsonl` -> one JSON line per tool call with `id` (E-1, E-2, ...), `tool`, `arguments`, `ok`, `duration_ms`.
5. **REST API**: start `run.bat`, open http://127.0.0.1:8088/docs, `GET /health` returns `{"status":"ok",...}`. For `POST /diagnose`: click **Try it out**, open `rest_demo_body.json` (in the package root) in Notepad, copy its ONE line and paste it as the request body - keep it on a single line, a line break inside `incident_text` returns 422 `json_invalid`. Execute returns the 17-field diagnosis JSON. Invalid input (e.g. `requester_tier: "L9"`) returns HTTP 422 without starting a run.
6. **Full suite**: `python -m pytest tests -q` -> `65 passed` (includes the 10 mandatory safety tests).

## 9. Known Limitations

- **Synthetic data only**: the runtime reads a deterministic synthetic network (10 devices, 3 sites, demo day fixed to 2026-11-25). Real devices are NOT connected; a documented five-step adapter path ships in `docs/DEVICE_ONBOARDING.md` instead.
- **English only**: incident text parsing is English; site and device names must match the inventory.
- **One site scope per run**; unknown devices/sites are rejected rather than guessed around.
- **Latency** is dominated by the two model calls (a few seconds per run); verdicts themselves are instant.
- **Live LLM calls need the key**: without a valid key the planner and narrator fall back to the labelled deterministic mode; verdicts are unaffected because they never come from the model.
- **The agent is strictly read-only**: it proposes checks but never executes anything, and configuration-change requests are refused with exit code 2 by design.
