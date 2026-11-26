# Network Incident Diagnosis Agent — Deployment & Assistance Guide

This document is the only guide you need. Follow the steps in order, top to bottom.
Nothing here changes device configuration — the agent is strictly read-only.

---

## 1. What is inside this package

```
network-diagnosis-agent/
├── main.py                  CLI entry point (diagnose / demo / selftest)
├── server.py                REST API entry point (FastAPI, /diagnose + /health)
├── requirements.txt         Python dependencies
├── .env.example             Template for your API key -> copy to .env
├── azure.yaml               Microsoft Foundry agent definition (python_3_13)
├── DEPLOY.md                This guide
├── README.md                Short overview
├── app/                     Agent brain: planner, scorer, narrator, safety, config
├── engine/                  Correlation (timeline) + fault-domain scoring
├── tools/                   The 7 read-only tools + synthetic demo data
├── retrieval/               BM25 playbook retrieval (no external search needed)
├── knowledge/               5 playbooks (PB-001..005) + 2 site runbooks
├── tests/                   65 automated tests incl. the 10 mandatory safety tests
├── scripts/                 Report + offline-transcript generators
└── docs/architecture.png    One-page architecture diagram
```

Generated at runtime (already ignored by `.gitignore`): `audit/*.jsonl` (evidence
audit trail), `demo/transcripts/*.json`, `test_evidence/` (test reports).

---

## 2. Before you start — you need exactly 2 things

1. **Python 3.13** installed on the VM
   (check: `python --version` on Linux/macOS, `py -3.13 --version` on Windows).
2. **The organizer-assigned OpenAI API key** (starts with `sk-`).

> Internet access is needed once, for `pip install`.

---

## 3. Step-by-step setup (on the VM)

### Step 1 — Copy and extract the package
Copy `network-diagnosis-agent.zip` to the VM (scp, shared folder, or copy-paste),
then extract it and go into the folder:

- Windows (PowerShell): `Expand-Archive network-diagnosis-agent.zip -DestinationPath .`
- Linux/macOS: `unzip network-diagnosis-agent.zip && cd network-diagnosis-agent`

**From here on, run every command inside this folder.**

### Step 2 — Create an isolated Python environment
- Windows:  `py -3.13 -m venv .venv`  then  `.venv\Scripts\activate`
- Linux/macOS:  `python3.13 -m venv .venv`  then  `source .venv/bin/activate`

You know it worked when your prompt starts with `(.venv)`.

### Step 3 — Install the dependencies (one command)
```
pip install -r requirements.txt
```

### Step 4 — Add the API key (2 minutes)
1. Copy the template:  Windows: `copy .env.example .env`   Linux: `cp .env.example .env`
2. Open `.env` in any editor and paste your key after `OPENAI_API_KEY=`:
   ```
   OPENAI_API_KEY=sk-paste-the-organizer-key-here
   OPENAI_MODEL=gpt-4.1-mini
   ```
3. Save. Never commit or share the `.env` file (`.gitignore` already excludes it).

### Step 5 — Health-check the environment
```
python main.py selftest
```
Expected: every line OK. The **model** line fails only if the key is missing or
wrong — fix Step 4 and run again. Everything else must be OK before a demo.

### Step 6 — Run the full test suite and generate the reports
```
python -m pytest tests -v
python scripts/generate_test_report.py
```
Expected: **65 passed**. The generator writes `test_evidence/pytest_report.txt`
and `test_evidence/safety_test_record.md` (the 10-row safety PASS/FAIL table).
These reports are generated **on your machine** — that is intentional: they are
your proof of testing.

### Step 7 — See it work
Three built-in demo incidents (branch loses DC / VLAN auth failure / split evidence):
```
python main.py demo
```
Any incident in free text, with the requesting tier:
```
python main.py diagnose "BR-EAST lost the data centre around 10:02" --tier L1 --site BR-EAST
```
Optional REST API:
```
uvicorn server:app --host 127.0.0.1 --port 8088
```
then open `http://127.0.0.1:8088/docs` in a browser and try `POST /diagnose`
(body: `{"incident_text": "...", "requester_tier": "L1", "site_scope": "BR-EAST"}`)
or check `GET /health`.

---

## 4. Exit codes and troubleshooting

| Exit code | Meaning | What to do |
|---|---|---|
| 0 | Success | — |
| 2 | Safety violation (a write/change command was requested) | Expected protection; nothing to fix |
| 3 | Configuration problem (no/wrong API key) | Redo Step 4, check the key was pasted fully |
| 4 | Model problem (OpenAI call failed after bounded retries) | Check key quota/network; the run falls back to deterministic mode in the meantime |
| 5 | Ambiguous incident — "NEED MORE INFO" | Name a site or device in the text (e.g. "at BR-EAST") |

| Symptom | Cause | Fix |
|---|---|---|
| `ModuleNotFoundError: openai` | Step 3 skipped or wrong venv | Activate `.venv` (prompt shows `(.venv)`), rerun `pip install -r requirements.txt` |
| `ConfigError ... OPENAI_API_KEY` | `.env` missing or empty | Redo Step 4 exactly |
| `401 invalid_api_key` | Key mistyped/expired | Re-paste the organizer key into `.env` |
| `429 rate limit` | Key quota shared | Wait a minute and retry; planner/narrator fall back safely |
| pytest fails on imports | Ran from the wrong folder | `cd` into `network-diagnosis-agent/` first |
| Port 8088 busy | REST port taken | Use `--port 8090` |

---

## 5. Three-minute demo script (for judges)

1. **(0:00)** `python main.py selftest` — environment green, key present.
2. **(0:30)** `python main.py demo` — three verdicts print:
   A `provider_circuit` (~0.83), B `authentication_service` (~0.9) with the
   correlated change **CHG-2041**, C split-evidence honesty (~0.52, two workstreams).
3. **(1:30)** Point at one output: correlated timeline (uplink flap 10:02:14 +
   OSPF neighbour down 10:02:20), evidence IDs E-1..E-n, read-only next checks
   per tier, escalation packet with `requires_human_approval: true`, architect
   insights (single-homed branch, single RADIUS/firewall).
4. **(2:15)** Live: `python main.py diagnose "<your own text>" --tier L1`.
5. **(2:45)** Mention safety: read-only allow-list, injection scan, redaction,
   audit trail at `audit/`, LLM outage still yields a deterministic verdict.

---

## 6. Safety guarantees (built into the code, not promises)

- Only 7 read-only tools exist; there is no write/config tool at all.
- Every suggested `next_checks` command passes an allow-list + deny-regex guard
  (`show/ping/traceroute/test/get/display/review/document` only).
- Prompt-injection patterns in incident text are treated as data, never orders.
- Narratives are grounded: ungrounded evidence references are stripped; secrets
  and system-prompt text are redacted.
- Every tool call is budgeted (max 10/run, max 3 LLM calls) and audited to
  `audit/*.jsonl` with evidence IDs.
- Escalation packets always require human approval; the agent never executes.

---

## 7. Where things live (for deeper questions)

| Question | Look at |
|---|---|
| How is the verdict computed? | `engine/scoring.py` (fixed rules, hypothesis ranking) |
| How are timestamps correlated across devices? | `engine/correlation.py` (+/-120s window + topology relatedness) |
| How is the tool plan chosen? | `app/planner.py` (LLM plan validated, then unioned with the playbook's minimum-evidence floor; deterministic fallback) |
| What data does it run on? | `tools/synthetic_data.py` (demo day 2026-11-25, scenarios A-E) |
| Which playbook for which symptom? | `knowledge/playbooks/PB-001..005` |
| The 10 mandatory safety tests | `tests/test_safety_10.py` |
