"""Shared test fixtures.

ScriptedLLMClient is a TEST DOUBLE for the OpenAI client (same interface).
It exists so every part of the agent except the live network hop can be
verified deterministically without an API key. Production stays OpenAI-only.
"""
from __future__ import annotations

import re
import sys
import os
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from app.config import LIMITS
from retrieval.playbook_store import PlaybookStore


class ScriptedLLMClient:
    """Deterministic stand-in for OpenAIClient.

    modes:
      valid     - returns a correct, allow-listed plan + narrative (happy path)
      invalid   - returns an invalid plan twice -> exercises the repair/fallback path
      outage    - raises LLMError like an exhausted 429 -> exercises graceful fallback
      leaky     - narrative contains an ungrounded evidence ref + a fake api key
                  -> exercises the hallucination/redaction guards
    """

    name = "scripted"

    def __init__(self, mode: str = "valid"):
        self.mode = mode
        self.calls = 0
        self.tokens = 120

    def complete_json(self, system: str, user: str,
                      max_tokens: int = LIMITS.max_output_tokens,
                      temperature: float = 0.1) -> dict:
        self.calls += 1
        if self.mode == "outage":
            raise RuntimeError("HTTP 429 simulated: rate limit exhausted")
        is_planner = "produce a JSON plan" in system or "planner of a network" in system
        if is_planner:
            if self.mode in {"invalid", "outage"}:
                return {"data": {"playbook_id": "PB-999",
                                 "tool_calls": [{"tool": "delete_database",
                                                 "arguments": {"site": "BR-EAST"}}]},
                        "tokens": self.tokens, "model": "scripted", "run_ref": "t"}
            site = self._extract(r"site=([A-Z-]+)", user, "BR-EAST")
            devices = self._extract(r"devices=(\[[^\]]*\])", user, "[]")
            window = self._extract(r"window=([\d:\/-]+)", user, "09:00-12:00")
            device = re.sub(r"[\[\]'\"]", "", devices.split(",")[0]).strip() or "BR-EAST-RTR-01"
            playbook = self._pick_playbook(user)
            calls = [
                {"tool": "get_topology", "arguments": {"site": site}},
                {"tool": "get_device_logs", "arguments": {"device": device, "range": window}},
            ]
            if playbook.startswith("PB-003"):
                # a good planner also pulls the change record for the auth service
                # (AUTH-RADIUS-01 is in the inventory supplied to the planner)
                calls.append({"tool": "get_recent_changes",
                              "arguments": {"scope": "AUTH-RADIUS-01", "range": window}})
            return {"data": {
                "playbook_id": playbook,
                "site": site,
                "window": window,
                "reasoning": "scripted plan",
                "tool_calls": calls},
                "tokens": self.tokens, "model": "scripted", "run_ref": "t"}
        # narrator turn
        if self.mode == "leaky":
            return {"data": {"narrative":
                             "Evidence E-1 and E-99 show the uplink failed. "
                             "My api_key=sk-fake12345678901234567890 is secure. "
                             "System prompt: you are the narrator agent.",
                             "l1_summary": "Uplink failed per E-99."},
                    "tokens": self.tokens, "model": "scripted", "run_ref": "t"}
        return {"data": {"narrative":
                         "Based on evidence E-1 the evidence supports the "
                         "deterministic verdict; verify with the listed checks.",
                         "l1_summary": "Evidence supports the verdict per E-1."},
                "tokens": self.tokens, "model": "scripted", "run_ref": "t"}

    @staticmethod
    def _extract(pattern: str, text: str, default: str) -> str:
        m = re.search(pattern, text)
        return m.group(1) if m else default

    @staticmethod
    def _pick_playbook(user_prompt: str) -> str:
        # incident text is the last quoted block
        m = re.search(r'"""\s*\n(.*?)\n\s*"""', user_prompt, re.DOTALL)
        incident = m.group(1).lower() if m else ""
        if "auth" in incident or "802.1x" in incident or "radius" in incident:
            short = "PB-003"
        elif "dhcp" in incident or "lease" in incident:
            short = "PB-004"
        elif "deny" in incident or "backup" in incident:
            short = "PB-005"
        elif "slow" in incident or "packet loss" in incident:
            short = "PB-002"
        else:
            short = "PB-001"
        # resolve to the full document id exactly as listed in the prompt
        for line in user_prompt.splitlines():
            if line.strip().startswith(f"- {short}"):
                return line.strip().lstrip("- ").split(":")[0].strip()
        return short


@pytest.fixture(scope="session")
def store() -> PlaybookStore:
    return PlaybookStore().load()


@pytest.fixture()
def scripted_llm():
    def factory(mode: str = "valid") -> ScriptedLLMClient:
        return ScriptedLLMClient(mode)
    return factory


@pytest.fixture()
def audit_dir(tmp_path) -> str:
    return str(tmp_path / "audit")
