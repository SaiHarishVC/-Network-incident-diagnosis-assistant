"""Generate demo fallback transcripts WITHOUT an API key.

The API Usage Guide requires a demo fallback. These transcripts show the
full deterministic pipeline (planning fallback, tools, correlation, scoring,
narration fallback) for the three demo scenarios - exactly what the agent
produces if Wi-Fi or rate limits fail on demo day. With a key, the same
scenarios run live via `python main.py demo`.

Run from the project root:  python scripts/generate_demo_transcripts.py
"""
from __future__ import annotations

import json
import sys
from datetime import datetime
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

from app.agent import NetworkDiagnosisAgent          # noqa: E402
from retrieval.playbook_store import PlaybookStore   # noqa: E402
from main import DEMO_SCENARIOS                      # noqa: E402

OUT = ROOT / "demo" / "transcripts"
OUT.mkdir(parents=True, exist_ok=True)


def main() -> int:
    store = PlaybookStore().load()
    agent = NetworkDiagnosisAgent(llm=None, store=store)   # deterministic brain
    stamp = datetime.now().strftime("%Y%m%d-%H%M%S")
    for scenario in DEMO_SCENARIOS:
        tag = scenario["name"][0]
        result = agent.run(scenario["text"], requester_tier=scenario["tier"],
                           site_scope=scenario["site"])
        d = result.model_dump()
        path = OUT / f"fallback-{tag}-{stamp}.json"
        path.write_text(json.dumps({
            "scenario": scenario["name"],
            "incident_text": scenario["text"],
            "requester_tier": scenario["tier"],
            "note": "Offline deterministic fallback transcript (demo fallback evidence)",
            **d,
        }, indent=2), encoding="utf-8")
        print(f"[{scenario['name']}] domain={d['fault_domain']} "
              f"conf={d['confidence']} split={d['split_evidence']} "
              f"-> {path.name}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
