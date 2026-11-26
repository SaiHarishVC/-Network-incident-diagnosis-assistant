# Architecture - Network Incident Diagnosis Assistant

One page: components, agent workflow, models and tools, external services. See `docs/architecture.png` for the diagram.

## Components and how they connect

```
CLI (main.py)          REST API (server.py, FastAPI + uvicorn)
        \                    /
         v                  v
      +------------------------------+
      |        Safety layer          |  prompt-injection scan, 4000-char cap,
      |        (app/safety.py)       |  secret redaction, site-scope access control
      +------------------------------+
                     |
      +------------------------------+
      |     Diagnosis agent          |  app/agent.py - orchestrates the flow below
      |  planner -> tools -> engine  |
      |  -> escalation -> narrator   |
      +------------------------------+
         |            |             |
   retrieval/      tools/        engine/
   BM25 over       registry      correlation.py (+/-120 s clustering)
   knowledge/      (allow-list   scoring.py     (fixed-rule verdicts,
   (5 playbooks,   7 read-only                  split + indeterminate rules)
   2 runbooks)     tools, budget,
                   JSONL audit)
```

The OpenAI API key lives only in the backend environment on the VM (`.env`, loaded by `app/config.py`). The CLI, the REST API and any chat front end all reach the engine through backend processes - no client ever sees the key. The site scope supplied with each request is the access-control boundary.

## Agent workflow (one direction, no loops)

1. Incident text enters via CLI or `POST /diagnose` and passes the safety scan.
2. BM25 retrieval picks the playbook (5 playbooks PB-001..PB-005 + 2 site runbooks).
3. Planner (LLM call 1) proposes up to 6 read-only tool calls; output is validated, repaired once, then floor-merged with the playbook's own minimum-evidence plan; final fallback is the deterministic playbook plan.
4. Tool registry executes calls through the allow-list (7 tools, 10-call budget) and writes `audit/run-<id>.jsonl` (every tool call with arguments, evidence ID, duration).
5. Correlation engine clusters events across devices within +/-120 s; scoring engine ranks fault hypotheses with fixed rules (split evidence below 0.65 confidence or a narrow margin; indeterminate below 0.30).
6. Escalation builder produces the owner-routed packet with `requires_human_approval=true`.
7. Narrator (LLM call 2) writes the tier-aware explanation grounded to evidence IDs; a grounding guard strips unguarded claims; on failure a labelled deterministic narrative is used.
8. The 17-field JSON contract is returned (CLI prints it; REST returns it).

## Models and tools

- **Model**: one OpenAI mini-class deployment, `gpt-4.1-mini` by default (set via `OPENAI_MODEL`). Max 3 LLM calls per run (plan + optional repair + narrate), 800 output tokens each. Verdicts never come from the model.
- **Read-only tools** (the only tools that exist): `get_topology`, `get_device_logs`, `get_interface_stats`, `get_routing_state`, `get_firewall_logs`, `get_dhcp_dns_status`, `get_recent_changes` - all backed by the deterministic synthetic world in `tools/synthetic_data.py` (adapter-swappable per project behind the same contract).
- **Knowledge**: local BM25 index over YAML/Markdown playbooks and runbooks; no external search service.

## External services

- OpenAI Chat Completions (planning + narration only) - the only external API.
- Everything else is local: FastAPI serves the REST API; audit files are written under `audit/`; transcripts under `demo/transcripts/`.

## Layout

```
app/        agent, planner, narrator, safety, escalation, config, schemas, prompts
engine/     correlation + scoring (deterministic)
tools/      7 read-only tools + registry + synthetic world
retrieval/  BM25 + playbook store
knowledge/  5 playbooks + 2 site runbooks
tests/      65 tests incl. the 10 mandatory safety tests
docs/       architecture.png, DEVICE_ONBOARDING.md
onboarding/ Foundry agent template + OpenAPI tool spec (optional front ends)
main.py     CLI    server.py  REST API    run.bat  one-command start
```
