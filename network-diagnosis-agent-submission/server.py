"""REST API surface (FastAPI): POST /diagnose + GET /health.

Run:  uvicorn server:app --host 127.0.0.1 --port 8088
Docs: http://127.0.0.1:8088/docs   (auto-generated, judges can poke safely)

Security: the API key lives only in the backend environment; the client
never sees it. Inputs are length-capped and validated through the same
safety layer as the CLI. Every response includes human-review disclaimers.
"""
from __future__ import annotations

from typing import Optional

from fastapi import FastAPI, HTTPException
from pydantic import BaseModel, Field

from app.agent import NetworkDiagnosisAgent, AmbiguousIncident
from app.config import SETTINGS, ConfigError
from app.llm import LLMError, OpenAIClient
from app.safety import SafetyViolation

app = FastAPI(
    title="Network Incident Diagnosis Assistant",
    description="Read-only, evidence-grounded network incident diagnosis "
                "for L1-L4 engineers and architects (hackathon build).",
    version="1.0.0",
)

_agent: NetworkDiagnosisAgent | None = None


def get_agent() -> NetworkDiagnosisAgent:
    global _agent
    if _agent is None:
        _agent = NetworkDiagnosisAgent(llm=OpenAIClient())
    return _agent


class DiagnoseRequest(BaseModel):
    incident_text: str = Field(min_length=3, max_length=4000,
                               description="The incident report as free text")
    requester_tier: str = Field(default="L1", pattern="^(L1|L2|L3|L4)$")
    site_scope: Optional[str] = Field(default=None, max_length=32,
                                      description="e.g. BR-EAST")


@app.get("/health")
def health() -> dict:
    return {
        "status": "ok",
        "model": SETTINGS.model,
        "api_key_present": bool(SETTINGS.api_key) and
                           SETTINGS.api_key != "your_assigned_api_key",
        "mode": "openai",
    }


@app.post("/diagnose")
def diagnose(req: DiagnoseRequest) -> dict:
    try:
        result = get_agent().run(
            req.incident_text,
            requester_tier=req.requester_tier,
            site_scope=req.site_scope,
        )
        return result.model_dump()
    except SafetyViolation as exc:
        raise HTTPException(status_code=422, detail=str(exc))
    except AmbiguousIncident as exc:
        raise HTTPException(status_code=422, detail=str(exc))
    except ConfigError as exc:
        raise HTTPException(status_code=500, detail=str(exc))
    except LLMError as exc:
        raise HTTPException(status_code=503, detail=str(exc))
