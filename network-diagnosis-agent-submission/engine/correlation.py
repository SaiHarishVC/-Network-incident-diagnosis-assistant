"""Deterministic timestamp correlation engine.

Groups raw events from tool results into incident clusters:
two events belong together when they are close in time (default +/- 120s)
AND related in space (same device, topology-connected devices, or same site).
This is plain Python - no model involvement - so the correlated timeline is
reproducible and auditable.
"""
from __future__ import annotations

from datetime import datetime, timedelta
from typing import Optional

from tools import synthetic_data as W


class Event:
    __slots__ = ("ts", "device", "event", "severity", "evidence_ids", "kind")

    def __init__(self, ts: str, device: str, event: str,
                 severity: str = "info", evidence_ids: list[str] | None = None,
                 kind: str = "log"):
        self.ts = datetime.fromisoformat(ts)
        self.device = device
        self.event = event
        self.severity = severity if severity in {"info", "warning", "critical"} else "info"
        self.evidence_ids = evidence_ids or []
        self.kind = kind

    def as_dict(self) -> dict:
        return {"ts": self.ts.isoformat(), "device": self.device,
                "event": self.event, "severity": self.severity,
                "evidence_ids": self.evidence_ids}


# ---------- extraction ----------

def extract_events(evidence_pack: list[dict],
                   window: tuple[datetime, datetime]) -> list[Event]:
    """Turn tool results into timestamped events (only in-window ones)."""
    events: list[Event] = []

    def in_window(dt: datetime) -> bool:
        return window[0] <= dt <= window[1]

    for ev in evidence_pack:
        eid, tool, result, ok = ev["evidence_id"], ev["tool"], ev["result"], ev["ok"]
        if not ok:
            continue
        if tool == "get_device_logs":
            for line in result.get("lines", []):
                if in_window(datetime.fromisoformat(line["ts"])):
                    events.append(Event(line["ts"], result["device"],
                                        line["message"], line["severity"], [eid]))
        elif tool == "get_routing_state":
            for nb in result.get("ospf_neighbors", []):
                ts = nb.get("last_state_change")
                if ts and in_window(datetime.fromisoformat(ts)) and nb.get("state") != "FULL":
                    events.append(Event(ts, result["device"],
                                        f"OSPF neighbour {nb.get('neighbor_id')} "
                                        f"({nb.get('device')}) state {nb.get('state')}",
                                        "critical", [eid], kind="routing"))
        elif tool == "get_interface_stats":
            counters = result.get("counters", {})
            flap_ts = counters.get("last_flap")
            if flap_ts and in_window(datetime.fromisoformat(flap_ts)) \
                    and (counters.get("flaps_last_hour") or 0) > 0:
                events.append(Event(flap_ts, result["device"],
                                    f"interface {result['interface']} flapped "
                                    f"(flaps_last_hour={counters['flaps_last_hour']})",
                                    "critical", [eid], kind="interface"))
        elif tool == "get_firewall_logs":
            for flow in result.get("flows", []):
                if in_window(datetime.fromisoformat(flow["ts"])):
                    events.append(Event(flow["ts"], "DC-FW-01",
                                        f"{flow['action']}: {flow['src']} -> {flow['dst']} "
                                        f"{flow['port']} rule {flow['rule']}",
                                        "warning", [eid], kind="firewall"))
        elif tool == "get_recent_changes":
            for ch in result.get("changes", []):
                if in_window(datetime.fromisoformat(ch["window_start"])):
                    events.append(Event(ch["window_start"], ",".join(ch["scope"]),
                                        f"CHANGE {ch['change_id']}: {ch['title']} "
                                        f"(window {ch['window_start']}..{ch['window_end']})",
                                        "warning", [eid], kind="change"))
    # de-duplicate: identical (ts, device, message) collapse; a routing-state
    # event at the same instant as an OSPF log line merges into the log event
    merged: dict[tuple, Event] = {}
    for e in events:
        key = (e.ts, e.device)
        if key in merged:
            base = merged[key]
            if e.kind == "routing" and base.kind == "log":
                for eid in e.evidence_ids:
                    if eid not in base.evidence_ids:
                        base.evidence_ids.append(eid)
                continue
            if base.kind == "routing" and e.kind == "log":
                for eid in base.evidence_ids:
                    if eid not in e.evidence_ids:
                        e.evidence_ids.append(eid)
                merged[key] = e
                continue
            if base.event == e.event:
                for eid in e.evidence_ids:
                    if eid not in base.evidence_ids:
                        base.evidence_ids.append(eid)
                continue
            merged[(e.ts, e.device, len(merged))] = e
        else:
            merged[key] = e
    return list(merged.values())


# ---------- topology awareness ----------

def _adjacency() -> dict[str, set[str]]:
    adj: dict[str, set[str]] = {}
    for link in W.TOPOLOGY["links"]:
        a, b = link.get("a"), link.get("b")
        adj.setdefault(a, set()).add(b)
        adj.setdefault(b, set()).add(a)
    return adj


def _topology_connected(dev_a: str, dev_b: str, max_hops: int = 3) -> bool:
    adj = _adjacency()
    if dev_a == dev_b:
        return True
    frontier, visited = {dev_a}, {dev_a}
    for _ in range(max_hops):
        nxt: set[str] = set()
        for node in frontier:
            nxt |= adj.get(node, set()) - visited
        if dev_b in nxt:
            return True
        visited |= nxt
        frontier = nxt
        if not frontier:
            return False
    return False


# ---------- clustering ----------

def correlate(events: list[Event], window_s: int = 120) -> list[dict]:
    """Union-find clustering by time-window + spatial relatedness."""
    n = len(events)
    parent = list(range(n))

    def find(i: int) -> int:
        while parent[i] != i:
            parent[i] = parent[parent[i]]
            i = parent[i]
        return i

    def union(i: int, j: int) -> None:
        parent[find(i)] = find(j)

    for i in range(n):
        for j in range(i + 1, n):
            dt = abs((events[i].ts - events[j].ts).total_seconds())
            if dt > window_s:
                continue
            same_device = events[i].device == events[j].device
            same_site = (W.DEVICES.get(events[i].device, {}).get("site")
                         == W.DEVICES.get(events[j].device, {}).get("site")
                         and W.DEVICES.get(events[i].device))
            connected = _topology_connected(events[i].device, events[j].device)
            if same_device or same_site or connected:
                union(i, j)

    clusters: dict[int, list[Event]] = {}
    for idx in range(n):
        clusters.setdefault(find(idx), []).append(events[idx])

    out = []
    for members in clusters.values():
        members.sort(key=lambda e: e.ts)
        devices = {e.device for e in members}
        out.append({
            "events": members,
            "devices": sorted(devices),
            "cross_device": len(devices) > 1,
            "has_change_event": any(e.kind == "change" for e in members),
            "span_s": (members[-1].ts - members[0].ts).total_seconds(),
            "start": members[0].ts.isoformat(),
            "end": members[-1].ts.isoformat(),
        })
    out.sort(key=lambda c: (-len(c["events"]), c["start"]))
    return out


def related_window(a: Event, b: Event, window_s: int = 120) -> bool:
    return abs((a.ts - b.ts).total_seconds()) <= window_s


def find_cluster_for(clusters: list[dict], needle: str) -> Optional[dict]:
    for c in clusters:
        if any(needle.lower() in e.event.lower() for e in c["events"]):
            return c
    return None
