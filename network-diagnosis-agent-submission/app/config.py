"""Central configuration for the Network Diagnosis Assistant.

All limits are intentional safety controls (cost + runaway-loop protection)
and every one of them is asserted by the test suite.
"""
from __future__ import annotations

import os
from dataclasses import dataclass, field

from dotenv import load_dotenv

load_dotenv()


class ConfigError(RuntimeError):
    """Raised when required configuration is missing or invalid."""


@dataclass(frozen=True)
class Limits:
    max_input_chars: int = 4000          # incident text cap (invalid-input guard)
    max_tool_calls: int = 10             # hard tool-call budget per run
    max_tool_calls_per_plan: int = 6     # planner may not ask for more
    max_llm_calls: int = 3               # hard cap: 1 plan + 1 repair + 1 narrate
    max_output_tokens: int = 800         # per LLM call (cost guard)
    llm_max_retries: int = 2             # bounded retries on 429/timeout
    correlation_window_s: int = 120      # +/- seconds for timeline clustering
    max_time_range_hours: int = 24       # any log/query range cap
    confidence_split_margin: float = 0.12   # below this margin => evidence is "split"
    confidence_unknown_floor: float = 0.30  # below this => "indeterminate", no guessing


@dataclass(frozen=True)
class Settings:
    model: str = os.getenv("OPENAI_MODEL", "gpt-4.1-mini")
    api_key: str | None = os.getenv("OPENAI_API_KEY")
    requester_tier: str = os.getenv("DEFAULT_TIER", "L1")
    audit_dir: str = os.getenv("AUDIT_DIR", os.path.join(os.path.dirname(__file__), "..", "audit"))
    limits: Limits = field(default_factory=Limits)
    # Demo date: all synthetic evidence lives on this day (Asia/Kolkata).
    demo_day: str = os.getenv("DEMO_DAY", "2026-11-25")

    def require_api_key(self) -> str:
        """OpenAI-only mode: the agent refuses to start a diagnosis without a key."""
        if not self.api_key or self.api_key.strip() in {"", "your_assigned_api_key"}:
            raise ConfigError(
                "OPENAI_API_KEY is missing. Copy .env.example to .env and paste the "
                "API key assigned to you by the hackathon organisers. Never commit .env."
            )
        return self.api_key


SETTINGS = Settings()
LIMITS = SETTINGS.limits
