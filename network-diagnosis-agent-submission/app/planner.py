"""Incident understanding + tool planning.

Two-layer design (reliability by construction):
1. deterministic context extraction: site / device / interface / time window
   pulled out of the incident text with plain regexes over the inventory;
2. LLM planning call constrained by validation. If the model's plan is
   invalid after one bounded repair attempt, the playbook's own deterministic
   tool plan is used - so a run can never be blocked by a bad model answer.
"""
from __future__ import annotations

import json
import re
from datetime import datetime, timedelta

from app.config import LIMITS
from app.prompts import PLANNER_SYSTEM
from retrieval.playbook_store import PlaybookStore, Playbook
from tools import synthetic_data as W
from tools.registry import ToolRegistry, ALLOWLIST
from tools.network_tools import ToolInputError

_VARIABLES_DOC = """
Inventory (ground truth - you may ONLY reference these):
Devices: {devices}
Sites: {sites}
Branch uplink interface: {uplinks}
"""

_TIME_RE = re.compile(r"\b([01]?\d|2[0-3]):([0-5]\d)\b")
_SITE_RE = re.compile(r"\b(DC-NORTH|BR-EAST|BR-WEST)\b", re.IGNORECASE)
_DEVICE_RE = re.compile(r"\b([A-Z]{2}[- ][A-Z0-9]{2,}[- ]\d{2})\b|\b(DC-CORE-\d+|BR-[A-Z]+-[A-Z]+-\d+|BR-[A-Z]+-SW-\d+|DC-FW-\d+|DC-DHCP-\d+|AUTH-RADIUS-\d+)\b")
_IFACE_RE = re.compile(r"\b(Gi|Te|Se|Eth)[0-9]+/[0-9]+(?:/[0-9]+)?\b", re.IGNORECASE)
_IP_RE = re.compile(r"\b(?:\d{1,3}\.){3}\d{1,3}\b")


def extract_context(text: str, site_scope: str | None,
                    demo_day: str = W.DEMO_DAY) -> dict:
    """Deterministic extraction - no model involved."""
    site = site_scope
    if not site:
        m = _SITE_RE.search(text)
        site = m.group(1).upper() if m else None

    devices = [m.group(0).upper().replace(" ", "-") for m in _DEVICE_RE.finditer(text)]
    devices = [d for d in dict.fromkeys(devices) if d in W.DEVICES]

    ifaces = [m.group(0) for m in _IFACE_RE.finditer(text)]
    ips = list(dict.fromkeys(_IP_RE.findall(text)))

    times = sorted({f"{demo_day}T{h:0>2}:{m}" for h, m in _TIME_RE.findall(text)})
    if times:
        t0 = datetime.fromisoformat(times[0]) - timedelta(minutes=45)
        t1 = datetime.fromisoformat(times[-1]) + timedelta(minutes=45)
    else:
        t0 = datetime.fromisoformat(f"{demo_day}T09:00:00")
        t1 = datetime.fromisoformat(f"{demo_day}T12:00:00")
    window = (t0.replace(second=0), t1.replace(second=59))

    return {
        "site": site,
        "devices": devices,
        "interface": ifaces[0] if ifaces else None,
        "ips": ips,
        "window": window,
    }


def resolve_variables(playbook: Playbook, ctx: dict) -> dict:
    """Map playbook placeholders to ground-truth values from the inventory."""
    site = ctx.get("site") or "BR-EAST"
    branch_router = W.BRANCH_ROUTER.get(site, "DC-CORE-01")
    uplink = W.UPLINK_IF.get(site, "Gi0/0/1")
    firewall = next((d for d, meta in W.DEVICES.items()
                     if "firewall" in meta["role"]), "DC-FW-01")
    dhcp_server = next((d for d, meta in W.DEVICES.items()
                        if "DHCP" in meta["role"]), "DC-DHCP-01")
    radius_server = next((d for d, meta in W.DEVICES.items()
                          if "RADIUS" in meta["role"]), "AUTH-RADIUS-01")
    device = ctx["devices"][0] if ctx.get("devices") else branch_router
    port = ctx.get("interface") or "Gi1/0/24"
    w0, w1 = ctx["window"]
    window = f"{w0.strftime('%H:%M')}-{w1.strftime('%H:%M')}"
    src = ctx["ips"][0] if ctx.get("ips") else "*"
    dst = ctx["ips"][1] if len(ctx.get("ips") or []) > 1 else "*"
    return {
        "$site": site, "$branch_router": branch_router, "$uplink": uplink,
        "$device": device, "$port": port, "$window": window,
        "$fw_device": firewall, "$dhcp_server": dhcp_server,
        "$radius_server": radius_server,
        "$src": src, "$dst": dst,
    }


def materialise_plan(plan_lines: list[str], variables: dict) -> list[dict]:
    """Turn playbook plan lines into concrete tool calls."""
    calls: list[dict] = []
    for line in plan_lines:
        m = re.match(r"get_\w+\(", line)
        if not m:
            continue
        tool = line.split("(", 1)[0].strip()
        args_txt = line[line.index("(") + 1: line.rindex(")")]
        args = {}
        for part in args_txt.split(","):
            if "=" not in part:
                continue
            key, val = part.split("=", 1)
            key, val = key.strip(), val.strip()
            args[key] = variables.get(val, val)
        calls.append({"tool": tool, "arguments": args})
    return calls


class Planner:
    def __init__(self, store: PlaybookStore, llm):
        self.store = store
        self.llm = llm

    def _merge_floor(self, playbook_id: str, calls: list[dict], registry: ToolRegistry,
                     variables: dict) -> list[dict]:
        """Minimum-evidence floor: union of the LLM plan with the playbook's own
        tool plan. The LLM plan stays first (targeted calls); playbook calls the
        LLM forgot (change records, server-side logs, topology) are appended so
        verdict quality never depends on how verbose the model felt that day."""
        playbook = self.store.playbooks.get(playbook_id)
        if playbook is None or not getattr(playbook, "tool_plan", None):
            return calls

        def key(c: dict) -> tuple:
            return (c["tool"], json.dumps(c["arguments"], sort_keys=True))

        seen = {key(c) for c in calls}
        merged = list(calls)
        for floor_call in materialise_plan(playbook.tool_plan, variables):
            try:
                floor_call["arguments"] = registry.validate(floor_call["tool"],
                                                            floor_call["arguments"])
            except ToolInputError:
                continue  # floor must never introduce an unsafe call
            if key(floor_call) not in seen:
                seen.add(key(floor_call))
                merged.append(floor_call)
        # keep the run inside the per-plan limit (LLM calls have priority)
        return merged[: LIMITS.max_tool_calls_per_plan + 2]

    def _validate_plan(self, plan: dict, ctx: dict, registry: ToolRegistry) -> tuple[str, list[dict]]:
        """Validate the LLM plan; returns (playbook_id, tool_calls)."""
        playbook_id = str(plan.get("playbook_id", "")).upper()
        playbook = self.store.playbooks.get(playbook_id)
        if playbook is None:
            raise ToolInputError(f"unknown playbook '{playbook_id}'")

        calls = plan.get("tool_calls") or []
        if not isinstance(calls, list):
            raise ToolInputError("tool_calls must be a list")
        if len(calls) > LIMITS.max_tool_calls_per_plan:
            raise ToolInputError(
                f"plan requests {len(calls)} tool calls; limit is "
                f"{LIMITS.max_tool_calls_per_plan}")

        validated: list[dict] = []
        for call in calls[: LIMITS.max_tool_calls_per_plan]:
            tool = str(call.get("tool", "")).strip()
            args = call.get("arguments") or {}
            clean = registry.validate(tool, args)   # raises if not allow-listed
            validated.append({"tool": tool, "arguments": clean})
        return playbook_id, validated

    def plan(self, incident_text: str, ctx: dict, registry: ToolRegistry) -> dict:
        """Return {'playbook', 'playbook_id', 'tool_calls', 'plan_mode', 'reason'}."""
        best, score = self.store.best_playbook(incident_text)
        fallback_playbook = best or next(iter(self.store.playbooks.values()))
        variables = resolve_variables(fallback_playbook, ctx)

        inventory = _VARIABLES_DOC.format(
            devices=", ".join(sorted(W.DEVICES)),
            sites=", ".join(sorted(W.SITES)),
            uplinks=str({k: v for k, v in W.UPLINK_IF.items()}),
        )
        playbook_list = "\n".join(
            f"- {pid}: {pb.title} (symptoms: {'; '.join(pb.symptoms[:4])})"
            for pid, pb in self.store.playbooks.items())
        allow_list = "\n".join(
            f"- {name}: required args {spec['required']}"
            for name, spec in ALLOWLIST.items())
        user_prompt = (
            f"{inventory}\nPlaybooks:\n{playbook_list}\n\nTool allow-list:\n{allow_list}\n\n"
            f"Context extracted from the incident text (ground truth):\n"
            f"site={ctx.get('site')}, devices={ctx.get('devices')}, "
            f"interface={ctx.get('interface')}, window={variables['$window']}\n\n"
            f"Incident report:\n\"\"\"\n{incident_text}\n\"\"\"\n\n"
            f"Produce the JSON plan now."
        )

        if self.llm is not None:
            try:
                reply = self.llm.complete_json(PLANNER_SYSTEM, user_prompt,
                                               max_tokens=LIMITS.max_output_tokens)
            except Exception:  # noqa: BLE001 - LLM outage/rate-limit: use the deterministic plan
                reply = None
            if reply is not None:
                data = reply["data"] if "data" in reply else reply
                try:
                    playbook_id, calls = self._validate_plan(data, ctx, registry)
                    calls = self._merge_floor(playbook_id, calls, registry, variables)
                    return {"playbook": self.store.playbooks[playbook_id],
                            "playbook_id": playbook_id, "tool_calls": calls,
                            "plan_mode": "llm",
                            "reason": data.get("reasoning", ""), "llm_tokens": reply.get("tokens", 0)}
                except ToolInputError as exc:
                    # one bounded repair attempt, then deterministic fallback
                    try:
                        data["repair_error"] = str(exc)
                        data["tool_calls"] = []  # force a clean retry
                        reply2 = self.llm.complete_json(
                            PLANNER_SYSTEM + f"\nYour previous plan failed validation: {exc}. "
                            "Fix the JSON plan and return ONLY the corrected JSON.",
                            user_prompt, max_tokens=LIMITS.max_output_tokens)
                        data2 = reply2["data"] if "data" in reply2 else reply2
                        playbook_id, calls = self._validate_plan(data2, ctx, registry)
                        calls = self._merge_floor(playbook_id, calls, registry, variables)
                        return {"playbook": self.store.playbooks[playbook_id],
                                "playbook_id": playbook_id, "tool_calls": calls,
                                "plan_mode": "llm_repaired",
                                "reason": "plan repaired after validation error",
                                "llm_tokens": reply2.get("tokens", 0)}
                    except Exception:  # noqa: BLE001 - fall through to deterministic plan
                        pass

        # deterministic fallback: the playbook's own tool plan
        calls = materialise_plan(fallback_playbook.tool_plan, variables)
        if not calls:
            raise ToolInputError(
                "playbook has no executable tool plan and no valid LLM plan")
        return {"playbook": fallback_playbook,
                "playbook_id": fallback_playbook.doc_id,
                "tool_calls": calls, "plan_mode": "deterministic_fallback",
                "reason": "playbook-defined plan", "llm_tokens": 0}
