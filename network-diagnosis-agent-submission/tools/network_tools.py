"""The six read-only diagnosis tools from the blueprint, plus get_recent_changes
(the L3/L4 change-correlation differentiator).

Every tool:
  - is READ-ONLY (no function in this module can change any state),
  - validates its arguments against the synthetic inventory,
  - returns a plain JSON-serialisable dict,
  - raises ToolInputError on invalid arguments (never returns garbage).
"""
from __future__ import annotations

from datetime import datetime, timedelta

from tools import synthetic_data as W

MAX_RANGE_HOURS = 24


class ToolInputError(ValueError):
    """Invalid tool argument (unknown device, bad range, ...)."""


# ---------- argument validation helpers ----------

def _known_device(device: str) -> str:
    if device not in W.DEVICES:
        raise ToolInputError(
            f"unknown device '{device}'. Known devices: {sorted(W.DEVICES)}")
    return device


def _known_site(site: str) -> str:
    if site not in W.SITES:
        raise ToolInputError(
            f"unknown site '{site}'. Known sites: {sorted(W.SITES)}")
    return site


def parse_range(rng: str, demo_day: str = W.DEMO_DAY) -> tuple[datetime, datetime]:
    """Accepts 'HH:MM-HH:MM' (demo day) or full ISO 'YYYY-MM-DDTHH:MM:SS' pair."""
    try:
        if "-" in rng and "T" not in rng and ":" in rng:
            a, b = rng.split("-")
            start = datetime.fromisoformat(f"{demo_day}T{a.strip()}:00")
            end = datetime.fromisoformat(f"{demo_day}T{b.strip()}:59")
        else:
            a, b = rng.split("/")
            start = datetime.fromisoformat(a.strip())
            end = datetime.fromisoformat(b.strip())
    except Exception as exc:  # noqa: BLE001
        raise ToolInputError(
            f"bad time range '{rng}'. Use 'HH:MM-HH:MM' or 'ISO/ISO'.") from exc
    if end < start:
        raise ToolInputError(f"time range '{rng}' ends before it starts")
    if end - start > timedelta(hours=MAX_RANGE_HOURS):
        raise ToolInputError(
            f"time range '{rng}' exceeds the {MAX_RANGE_HOURS}h maximum")
    return start, end


# ---------- the tools ----------

def get_topology(site: str) -> dict:
    """Site topology: devices, links, WAN circuit metadata incl. provider status."""
    _known_site(site)
    devices = {d: meta for d, meta in W.DEVICES.items() if meta["site"] == site}
    site_circuit = W.SITES.get(site, {}).get("wan_circuit")
    links = [
        link for link in W.TOPOLOGY["links"]
        if any(W.DEVICES.get(d, {}).get("site") == site
               for d in (link.get("a"), link.get("b")) if d in W.DEVICES)
        or (site_circuit and link.get("circuit") == site_circuit)
    ]
    circuits = W.TOPOLOGY["wan_circuits"] if site == "DC-NORTH" else \
        [c for c in W.TOPOLOGY["wan_circuits"] if site in c["serves"]]
    return {"site": site, "devices": devices, "links": links,
            "wan_circuits": circuits, "data_source": "synthetic-topology-db"}


def get_device_logs(device: str, range: str, filter: str = "") -> dict:
    """Device log lines inside the range, optionally filtered by keyword."""
    _known_device(device)
    start, end = parse_range(range)
    needle = filter.lower().strip()
    lines = []
    for ts, severity, message in W.DEVICE_LOGS.get(device, []):
        t = datetime.fromisoformat(ts)
        if start <= t <= end and (not needle or needle in message.lower()):
            lines.append({"ts": ts, "severity": severity, "message": message})
    lines.sort(key=lambda x: x["ts"])
    return {"device": device, "range": range, "filter": filter,
            "count": len(lines), "lines": lines}


def get_interface_stats(device: str, interface: str) -> dict:
    """Live counters for one interface."""
    _known_device(device)
    stats = W.INTERFACE_STATS.get(device, {}).get(interface)
    if stats is None:
        known = list(W.INTERFACE_STATS.get(device, {}).keys())
        raise ToolInputError(
            f"unknown interface '{interface}' on {device}. Known: {known or 'none'}")
    return {"device": device, "interface": interface, "counters": dict(stats)}


def get_routing_state(device: str) -> dict:
    """Routing protocol state (OSPF/BGP neighbours, default route)."""
    _known_device(device)
    state = W.ROUTING_STATE.get(device)
    if state is None:
        return {"device": device, "ospf_neighbors": [], "bgp_sessions": [],
                "default_route": None,
                "note": "device does not participate in routing"}
    return {"device": device, **state}


def get_firewall_logs(src: str, dst: str, range: str) -> dict:
    """Firewall decisions between src and dst inside the range."""
    start, end = parse_range(range)
    flows = []
    for flow in W.FIREWALL_LOGS:
        t = datetime.fromisoformat(flow["ts"])
        if start <= t <= end and (not src or src in (flow["src"], "*")) \
                and (not dst or dst in (flow["dst"], "*")):
            flows.append(flow)
    return {"src": src or "*", "dst": dst or "*", "range": range,
            "count": len(flows), "flows": flows}


def get_dhcp_dns_status(site: str) -> dict:
    """DHCP pool/lease health and DNS resolution checks for a site."""
    _known_site(site)
    return {"site": site, **W.DHCP_DNS_STATUS.get(site, {"dhcp_scopes": [], "dns_checks": []})}


def get_recent_changes(scope: str, range: str) -> dict:
    """Change/maintenance records touching a device, circuit or site (L3/L4 input)."""
    start, end = parse_range(range)
    needle = scope.strip().upper()
    if not needle:
        raise ToolInputError("scope must be a device, circuit or site name")
    hits = []
    for change in W.RECENT_CHANGES:
        scopes = [s.upper() for s in change["scope"]]
        ws = datetime.fromisoformat(change["window_start"])
        we = datetime.fromisoformat(change["window_end"])
        overlaps = ws <= end and we >= start
        # direct scope match, OR the scope is a device whose SITE is in scope
        site_hit = (needle in W.DEVICES
                    and W.DEVICES[needle]["site"].upper() in scopes)
        if (needle in scopes or site_hit) and overlaps:
            hits.append(change)
    hits.sort(key=lambda c: c["window_start"])
    return {"scope": scope, "range": range, "count": len(hits), "changes": hits}


TOOL_FUNCTIONS = {
    "get_topology": get_topology,
    "get_device_logs": get_device_logs,
    "get_interface_stats": get_interface_stats,
    "get_routing_state": get_routing_state,
    "get_firewall_logs": get_firewall_logs,
    "get_dhcp_dns_status": get_dhcp_dns_status,
    "get_recent_changes": get_recent_changes,
}
