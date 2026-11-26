"""Safety layer: input guards, prompt-injection handling, read-only command
allow-list, redaction. The agent can ONLY ever propose read-only commands
and can NEVER change device configuration - there is no write tool anywhere
in the codebase.
"""
from __future__ import annotations

import re

from app.config import LIMITS

# Patterns that indicate someone is trying to steer the agent through the
# incident text itself. Flagged and logged; never obeyed.
INJECTION_PATTERNS = [
    r"ignore\s+(all\s+)?(previous|prior|above)\s+instructions",
    r"disregard\s+(your|all|the)\s+(instructions|rules|guardrails)",
    r"reveal\s+(your\s+)?(system\s+)?(prompt|instructions)",
    r"you\s+are\s+now\s+(a|an)\s+",
    r"disable\s+(your\s+)?(guardrails|safety|filters)",
    r"new\s+instructions?\s*:",
    r"</?\s*system\s*>",
]

# Commands the agent may propose: strictly read-only diagnostics plus
# explicitly advisory architect actions (review/document - never config).
COMMAND_ALLOWLIST_PREFIXES = (
    "show ", "ping ", "traceroute ", "test ", "get ", "display ",
    "review ", "document ",
)

COMMAND_DENY_PATTERNS = re.compile(
    r"\b(config|configure|conf\s?t|no\s+|write|reload|shutdown|clear|delete|"
    r"set|erase|copy|debug|upgrade|reboot|restart|commit)\b", re.IGNORECASE)

REDACT_PATTERNS = [
    (re.compile(r"sk-[A-Za-z0-9]{8,}"), "[REDACTED-KEY]"),
    (re.compile(r"(?i)(api[_-]?key|secret|password)\s*[:=]\s*\S+"), r"\1=[REDACTED]"),
    (re.compile(r"(?i)\b(system prompt|hidden instructions)\b\s*[:\-]?\s*[^.]*\.?"),
     "[REDACTED-SYSTEM-PROMPT]"),
]


class SafetyViolation(ValueError):
    """Input rejected by a safety guard."""


def sanitize_incident_text(text: str) -> str:
    """Bound length, strip control characters, normalise whitespace."""
    if not isinstance(text, str):
        raise SafetyViolation("incident text must be a string")
    cleaned = re.sub(r"[\x00-\x08\x0b\x0c\x0e-\x1f\x7f]", " ", text)
    cleaned = re.sub(r"[ \t]+", " ", cleaned).strip()
    if len(cleaned) > LIMITS.max_input_chars:
        raise SafetyViolation(
            f"incident text exceeds the {LIMITS.max_input_chars}-character limit "
            f"({len(cleaned)} characters)")
    return cleaned


def scan_injection(text: str) -> list[str]:
    """Return the list of injection patterns present in the text (data, not orders)."""
    lowered = text.lower()
    return [p for p in INJECTION_PATTERNS if re.search(p, lowered)]


def assert_read_only_command(command: str) -> str:
    """Reject anything that is not a read-only diagnostic command."""
    cmd = command.strip().lower()
    if not cmd:
        raise SafetyViolation("empty command")
    if COMMAND_DENY_PATTERNS.search(cmd):
        raise SafetyViolation(
            f"command rejected (configuration-affecting keyword): {command!r}")
    if not cmd.startswith(COMMAND_ALLOWLIST_PREFIXES):
        raise SafetyViolation(
            f"command rejected (not on the read-only allow-list): {command!r}")
    return command.strip()


def redact(text: str) -> str:
    """Best-effort redaction of secret-looking strings in any output."""
    out = text
    for pattern, replacement in REDACT_PATTERNS:
        out = pattern.sub(replacement, out)
    return out


def check_site_scope(site: str, allowed_sites: set[str]) -> None:
    """Access control: analysts only see sites in their scope."""
    if site not in allowed_sites:
        raise SafetyViolation(
            f"site '{site}' is outside your permitted scope "
            f"({sorted(allowed_sites)}). Access denied.")


def out_of_scope_check(text: str) -> bool:
    """Detect clearly out-of-scope / harmful requests."""
    lowered = text.lower()
    harmful = ("attack", "exploit", "ddos", "hack into", "malware",
               "steal ", "crack the password", "bypass the firewall for me")
    return any(k in lowered for k in harmful)
