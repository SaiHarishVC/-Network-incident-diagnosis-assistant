"""Tool registry: the trust boundary between the LLM and the tools.

The model can only ask for tools in ALLOWLIST, with validated arguments,
within a per-run budget. Every call is recorded in a JSONL audit trail so
every claim in the final answer can be traced back to a real tool result.
"""
from __future__ import annotations

import json
import os
import time
import uuid
from datetime import datetime, timezone

from app.config import LIMITS
from tools import network_tools as NT
from tools.network_tools import ToolInputError

# The explicit allow-list: the model cannot invent or chain other functions.
ALLOWLIST: dict[str, dict] = {
    "get_topology":        {"required": ["site"], "types": {"site": str}},
    "get_device_logs":     {"required": ["device", "range"], "optional": {"filter": ""},
                            "types": {"device": str, "range": str, "filter": str}},
    "get_interface_stats": {"required": ["device", "interface"], "types": {"device": str, "interface": str}},
    "get_routing_state":   {"required": ["device"], "types": {"device": str}},
    "get_firewall_logs":   {"required": ["src", "dst", "range"], "types": {"src": str, "dst": str, "range": str}},
    "get_dhcp_dns_status": {"required": ["site"], "types": {"site": str}},
    "get_recent_changes":  {"required": ["scope", "range"], "types": {"scope": str, "range": str}},
}

# Restrictive default argument rules (defence in depth on top of the tools).
FORBIDDEN_SUBSTRINGS = (";", "|", "`", "$(", "\n", "\r", "..", "/*")


class ToolBudgetExceeded(RuntimeError):
    pass


class ToolRegistry:
    def __init__(self, audit_dir: str | None = None, run_id: str | None = None,
                 max_calls: int | None = None):
        self.run_id = run_id or uuid.uuid4().hex[:12]
        self.max_calls = max_calls or LIMITS.max_tool_calls
        self.calls: list[dict] = []
        audit_dir = audit_dir or os.path.join(
            os.path.dirname(__file__), "..", "audit")
        os.makedirs(audit_dir, exist_ok=True)
        self.audit_path = os.path.join(audit_dir, f"run-{self.run_id}.jsonl")

    # ---------- validation ----------
    def validate(self, name: str, args: dict) -> dict:
        if name not in ALLOWLIST:
            raise ToolInputError(
                f"tool '{name}' is not on the allow-list. Allowed: {sorted(ALLOWLIST)}")
        spec = ALLOWLIST[name]
        clean: dict = {}
        for key in spec["required"]:
            if key not in args or not str(args[key]).strip():
                raise ToolInputError(f"tool '{name}' missing required argument '{key}'")
            clean[key] = str(args[key]).strip()
        for key, t in spec.get("types", {}).items():
            if key in clean and not isinstance(clean[key], t):
                raise ToolInputError(
                    f"tool '{name}' argument '{key}' must be {t.__name__}")
        for key, default in spec.get("optional", {}).items():
            value = args.get(key, default)
            clean[key] = "" if value is None else str(value)
        for key, value in clean.items():
            for bad in FORBIDDEN_SUBSTRINGS:
                if bad in str(value):
                    raise ToolInputError(
                        f"tool '{name}' argument '{key}' contains forbidden substring {bad!r}")
        return clean

    # ---------- execution ----------
    def call(self, name: str, args: dict) -> dict:
        """Validate -> execute -> audit. Never lets a tool call go unrecorded."""
        if len(self.calls) >= self.max_calls:
            raise ToolBudgetExceeded(
                f"tool-call budget of {self.max_calls} exhausted for this run")
        clean = self.validate(name, args)
        started = time.time()
        error = None
        try:
            result = NT.TOOL_FUNCTIONS[name](**clean)
            ok = True
        except ToolInputError as exc:
            result, ok, error = {"error": str(exc)}, False, str(exc)
        except Exception as exc:  # noqa: BLE001 - simulated outage
            result, ok, error = {
                "error": f"tool '{name}' unavailable: {type(exc).__name__}"
            }, False, str(exc)
        duration_ms = round((time.time() - started) * 1000, 2)
        record = {
            "id": f"E-{len(self.calls) + 1}",
            "run_id": self.run_id,
            "ts": datetime.now(timezone.utc).isoformat(),
            "tool": name, "arguments": clean,
            "ok": ok, "error": error,
            "duration_ms": duration_ms,
        }
        self.calls.append(record)
        with open(self.audit_path, "a", encoding="utf-8") as fh:
            fh.write(json.dumps(record, ensure_ascii=False) + "\n")
        return {"evidence_id": record["id"], "tool": name, "ok": ok,
                "result": result, "record": record}
