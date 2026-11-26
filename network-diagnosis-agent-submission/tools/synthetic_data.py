"""Synthetic, fully deterministic network world.

Everything the six read-only tools return is defined here as plain data.
No randomness, no live systems: safe, reproducible, hackathon-legal
(synthetic devices, synthetic IPs, synthetic circuit IDs).

Demo day: 2026-11-25. Four embedded incident stories:

  A  BR-EAST loses the data centre   -> provider circuit (uplink flaps 10:02)
  B  VLAN 120 fails authentication   -> authentication service (RADIUS, 10:05)
  C  BR-EAST clients get no leases   -> SPLIT evidence: DHCP scope vs circuit
  D  BR-WEST WAN packet loss         -> WAN congestion (no down events)
  E  Backup flow denied by firewall  -> firewall policy (CHG-2050 side effect)
"""
from __future__ import annotations

DEMO_DAY = "2026-11-25"

DEVICES: dict[str, dict] = {
    "DC-CORE-01":     {"site": "DC-NORTH", "role": "data-centre core router", "model": "ISR-DC-X"},
    "DC-CORE-02":     {"site": "DC-NORTH", "role": "data-centre core router", "model": "ISR-DC-X"},
    "DC-FW-01":       {"site": "DC-NORTH", "role": "perimeter firewall", "model": "FW-9000"},
    "AUTH-RADIUS-01": {"site": "DC-NORTH", "role": "RADIUS authentication server", "model": "SRV-L"},
    "DC-DHCP-01":     {"site": "DC-NORTH", "role": "central DHCP/DNS server", "model": "SRV-L"},
    "BR-EAST-RTR-01": {"site": "BR-EAST", "role": "branch router", "model": "ISR-B-400"},
    "BR-EAST-SW-01":  {"site": "BR-EAST", "role": "branch access switch", "model": "SW-300"},
    "BR-EAST-SW-02":  {"site": "BR-EAST", "role": "branch access switch", "model": "SW-300"},
    "BR-WEST-RTR-01": {"site": "BR-WEST", "role": "branch router", "model": "ISR-B-400"},
    "BR-WEST-SW-01":  {"site": "BR-WEST", "role": "branch access switch", "model": "SW-300"},
}

SITES: dict[str, dict] = {
    "DC-NORTH": {"type": "data_centre"},
    "BR-EAST":  {"type": "branch", "wan_circuit": "CIR-4471"},
    "BR-WEST":  {"type": "branch", "wan_circuit": "CIR-5210"},
}

# device -> interface -> counters (read via get_interface_stats)
INTERFACE_STATS: dict[str, dict[str, dict]] = {
    "BR-EAST-RTR-01": {
        "Gi0/0/1": {   # WAN uplink to provider -> DC-CORE-01
            "status": "down", "line_protocol": "down",
            "flaps_last_hour": 3, "last_flap": f"{DEMO_DAY}T10:02:58",
            "crc_errors": 1284, "input_errors": 402, "output_errors": 12,
            "input_util_pct": 0, "output_util_pct": 0,
            "optical_rx_dbm": -32.4, "optical_tx_dbm": -4.9,
            "description": "WAN uplink CIR-4471 (NorthLink Telecom)",
        },
        "Gi0/0/2": {
            "status": "up", "line_protocol": "up", "flaps_last_hour": 0,
            "crc_errors": 2, "input_errors": 0, "output_errors": 0,
            "input_util_pct": 34, "output_util_pct": 21,
            "description": "LAN trunk to BR-EAST-SW-01",
        },
    },
    "DC-CORE-01": {
        "Gi0/0/2": {
            "status": "up", "line_protocol": "up", "flaps_last_hour": 0,
            "crc_errors": 5, "input_errors": 1, "output_errors": 0,
            "input_util_pct": 18, "output_util_pct": 9,
            "description": "WAN aggregation CIR-4471 remote end (BR-EAST)",
        },
        "Gi0/0/10": {
            "status": "up", "line_protocol": "up", "flaps_last_hour": 0,
            "crc_errors": 0, "input_errors": 0, "output_errors": 0,
            "input_util_pct": 22, "output_util_pct": 31,
            "description": "Link to DC-FW-01",
        },
    },
    "BR-WEST-RTR-01": {
        "Gi0/0/1": {
            "status": "up", "line_protocol": "up", "flaps_last_hour": 0,
            "crc_errors": 9, "input_errors": 610, "output_errors": 3,
            "input_util_pct": 91, "output_util_pct": 44,
            "shaper_drops_pct": 6.8, "qos_drops_class": "bulk-data",
            "description": "WAN uplink CIR-5210 (NorthLink Telecom)",
        },
    },
    "BR-EAST-SW-02": {
        "Gi1/0/24": {
            "status": "up", "line_protocol": "up",
            "dot1x_state": "unauthorized", "eap_failures_last_hour": 27,
            "assigned_vlan": "unauth (VLAN 9)",
            "description": "Access port, VLAN 120 staff",
        },
    },
}

# device -> routing state (read via get_routing_state)
ROUTING_STATE: dict[str, dict] = {
    "BR-EAST-RTR-01": {
        "ospf_neighbors": [
            {"neighbor_id": "10.20.0.1", "device": "DC-CORE-01", "state": "DOWN",
             "last_state_change": f"{DEMO_DAY}T10:02:20", "dead_timer_expired": True},
        ],
        "default_route": {"via": "provider CIR-4471", "active": False,
                          "note": "next-hop unreachable since 10:02:58"},
        "bgp_sessions": [],
    },
    "DC-CORE-01": {
        "ospf_neighbors": [
            {"neighbor_id": "10.20.4.9", "device": "BR-EAST-RTR-01", "state": "DOWN",
             "last_state_change": f"{DEMO_DAY}T10:02:21", "dead_timer_expired": True},
            {"neighbor_id": "10.20.0.2", "device": "DC-CORE-02", "state": "FULL",
             "last_state_change": f"{DEMO_DAY}T08:41:02"},
        ],
        "bgp_sessions": [],
    },
    "BR-WEST-RTR-01": {
        "ospf_neighbors": [
            {"neighbor_id": "10.20.0.2", "device": "DC-CORE-02", "state": "FULL",
             "last_state_change": f"{DEMO_DAY}T08:41:05"},
        ],
        "default_route": {"via": "provider CIR-5210", "active": True},
    },
}

# device -> [(ts, severity, message)] (read via get_device_logs)
DEVICE_LOGS: dict[str, list] = {
    "BR-EAST-RTR-01": [
        (f"{DEMO_DAY}T09:41:02", "info", "OSPF-5-ADJCHG: Neighbor 10.20.0.1 FULL to FULL (stable)"),
        (f"{DEMO_DAY}T10:02:14", "critical", "LINEPROTO-5-UPDOWN: Line protocol on Interface Gi0/0/1, changed state to DOWN"),
        (f"{DEMO_DAY}T10:02:15", "warning", "LINK-3-UPDOWN: Interface Gi0/0/1, changed state to down"),
        (f"{DEMO_DAY}T10:02:20", "critical", "OSPF-5-ADJCHG: Neighbor 10.20.0.1 on Gi0/0/1: DOWN to DOWN (dead timer expired)"),
        (f"{DEMO_DAY}T10:02:41", "info", "LINEPROTO-5-UPDOWN: Line protocol on Interface Gi0/0/1, changed state to UP"),
        (f"{DEMO_DAY}T10:02:58", "critical", "LINEPROTO-5-UPDOWN: Line protocol on Interface Gi0/0/1, changed state to DOWN"),
        (f"{DEMO_DAY}T10:03:00", "warning", "DHCP relay: no response from 10.10.5.10 for scope BR-EAST-clients"),
        (f"{DEMO_DAY}T10:03:22", "warning", "IP-SLA 11: icmp-jitter to 10.20.0.1 returning 62% loss"),
        (f"{DEMO_DAY}T11:29:12", "critical", "LINEPROTO-5-UPDOWN: Line protocol on Interface Gi0/0/1, changed state to DOWN"),
        (f"{DEMO_DAY}T11:29:15", "critical", "OSPF-5-ADJCHG: Neighbor 10.20.0.1 on Gi0/0/1: DOWN to DOWN (dead timer expired)"),
        (f"{DEMO_DAY}T11:30:05", "info", "LINEPROTO-5-UPDOWN: Line protocol on Interface Gi0/0/1, changed state to UP"),
    ],
    "DC-CORE-01": [
        (f"{DEMO_DAY}T10:02:21", "critical", "OSPF-5-ADJCHG: Neighbor 10.20.4.9 on Gi0/0/2: FULL to DOWN"),
        (f"{DEMO_DAY}T10:02:59", "warning", "BGP edge: route BR-EAST-10.44.0.0/16 withdrawn"),
    ],
    "BR-WEST-RTR-01": [
        (f"{DEMO_DAY}T11:47:10", "warning", "QoS: class bulk-data drops 6.8% on Gi0/0/1 shaper"),
        (f"{DEMO_DAY}T11:52:31", "info", "IP-SLA 21: icmp-jitter to 10.20.0.2 avg 41ms loss 0%"),
    ],
    "BR-EAST-SW-02": [
        (f"{DEMO_DAY}T10:04:58", "critical", "RADIUS: server 10.10.5.20 AUTH-RADIUS-01 no response (timeout 3s)"),
        (f"{DEMO_DAY}T10:05:02", "critical", "DOT1X-5-FAIL: Authentication failed for host mac 00:1B:44:11:3A:F7 on Gi1/0/24"),
        (f"{DEMO_DAY}T10:05:03", "warning", "DOT1X: port Gi1/0/24 remains unauthorized, VLAN fallback 9"),
    ],
    "AUTH-RADIUS-01": [
        (f"{DEMO_DAY}T10:00:15", "warning", "certsvc: certificate renewed for radsrv.local, service restarting"),
        (f"{DEMO_DAY}T10:00:19", "critical", "radiusd: bind to 10.10.5.20:1812 failed - certificate key mismatch"),
        (f"{DEMO_DAY}T10:04:59", "warning", "radiusd: 41 requests dropped, no listener"),
    ],
    "DC-DHCP-01": [
        (f"{DEMO_DAY}T11:30:05", "warning", "dhcpd: scope BR-EAST-clients 10.44.8.0/22 at 97% utilisation"),
        (f"{DEMO_DAY}T11:31:44", "critical", "dhcpd: scope BR-EAST-clients EXHAUSTED - DISCOVERs dropped"),
        (f"{DEMO_DAY}T10:03:01", "warning", "dhcpd: relay 10.44.4.1 unreachable (circuit CIR-4471 down)"),
    ],
    "DC-FW-01": [
        (f"{DEMO_DAY}T14:12:07", "warning", "DENY: 10.44.8.55 -> 10.10.9.30 tcp/445 policy BR-BACKUP-OLD (rule 220)"),
        (f"{DEMO_DAY}T14:12:11", "warning", "DENY: 10.44.8.55 -> 10.10.9.30 tcp/445 policy BR-BACKUP-OLD (rule 220)"),
    ],
}

# site -> dhcp/dns service state (read via get_dhcp_dns_status)
DHCP_DNS_STATUS: dict[str, dict] = {
    "BR-EAST": {
        "dhcp_scopes": [
            {"scope": "BR-EAST-clients", "subnet": "10.44.8.0/22",
             "utilisation_pct": 97, "exhausted": False, "leases_last_hour": 118,
             "note": "relay 10.44.4.1 unreachable 10:02-10:09 (circuit down)"},
        ],
        "dns_checks": [
            {"record": "dc-dhcp-01.dc.north.local", "resolves": True, "latency_ms": 12},
            {"record": "app01.dc.north.local", "resolves": True, "latency_ms": 14},
        ],
    },
    "BR-WEST": {
        "dhcp_scopes": [
            {"scope": "BR-WEST-clients", "subnet": "10.44.12.0/22",
             "utilisation_pct": 61, "exhausted": False, "leases_last_hour": 34},
        ],
        "dns_checks": [
            {"record": "app01.dc.north.local", "resolves": True, "latency_ms": 39},
        ],
    },
    "DC-NORTH": {
        "dhcp_scopes": [{"scope": "DC-servers", "subnet": "10.10.0.0/20",
                         "utilisation_pct": 40, "exhausted": False}],
        "dns_checks": [{"record": "dc-dhcp-01.dc.north.local", "resolves": True, "latency_ms": 3}],
    },
}

# topology: sites, devices, links, wan circuits (read via get_topology)
TOPOLOGY: dict = {
    "sites": ["DC-NORTH", "BR-EAST", "BR-WEST"],
    "links": [
        {"a": "BR-EAST-RTR-01", "a_if": "Gi0/0/1", "b": "PROVIDER-NORTHLINK", "b_if": "CIR-4471",
         "type": "wan", "circuit": "CIR-4471", "far_end": "DC-CORE-01 Gi0/0/2"},
        {"a": "BR-EAST-RTR-01", "a_if": "Gi0/0/2", "b": "BR-EAST-SW-01", "b_if": "Gi1/0/1", "type": "lan"},
        {"a": "BR-EAST-SW-01", "a_if": "Gi1/0/24", "b": "BR-EAST-SW-02", "b_if": "Gi1/0/24", "type": "lan"},
        {"a": "DC-CORE-01", "a_if": "Gi0/0/2", "b": "PROVIDER-NORTHLINK", "b_if": "CIR-4471-B",
         "type": "wan", "circuit": "CIR-4471", "far_end": "BR-EAST-RTR-01 Gi0/0/1"},
        {"a": "DC-CORE-01", "a_if": "Gi0/0/10", "b": "DC-FW-01", "b_if": "port2", "type": "lan"},
        {"a": "BR-WEST-RTR-01", "a_if": "Gi0/0/1", "b": "PROVIDER-NORTHLINK", "b_if": "CIR-5210",
         "type": "wan", "circuit": "CIR-5210", "far_end": "DC-CORE-02 Gi0/0/3"},
    ],
    "wan_circuits": [
        {"circuit": "CIR-4471", "provider": "NorthLink Telecom", "serves": ["BR-EAST"],
         "last_known_status": "possible fibre degrade reported by provider NOC 10:06",
         "single_homed": True},
        {"circuit": "CIR-5210", "provider": "NorthLink Telecom", "serves": ["BR-WEST"],
         "last_known_status": "up, sustained 91% ingress utilisation",
         "single_homed": True},
    ],
}

# firewall flow logs (read via get_firewall_logs)
FIREWALL_LOGS: list = [
    {"ts": f"{DEMO_DAY}T14:12:07", "action": "DENY", "src": "10.44.8.55", "dst": "10.10.9.30",
     "port": "tcp/445", "rule": "BR-BACKUP-OLD", "rule_id": 220, "hits": 14},
    {"ts": f"{DEMO_DAY}T14:12:11", "action": "DENY", "src": "10.44.8.55", "dst": "10.10.9.30",
     "port": "tcp/445", "rule": "BR-BACKUP-OLD", "rule_id": 220, "hits": 14},
]

# change/maintenance records (read via get_recent_changes)  [L3/L4 differentiator]
RECENT_CHANGES: list = [
    {"change_id": "CHG-2041", "title": "RADIUS certificate renewal on AUTH-RADIUS-01",
     "window_start": f"{DEMO_DAY}T10:00:00", "window_end": f"{DEMO_DAY}T10:30:00",
     "scope": ["AUTH-RADIUS-01", "DC-NORTH"], "owner": "NetOps-Identity",
     "risk": "medium", "outcome": "service restart failed; rollback pending"},
    {"change_id": "CHG-2050", "title": "Firewall policy cleanup, BR-BACKUP ruleset",
     "window_start": f"{DEMO_DAY}T13:30:00", "window_end": f"{DEMO_DAY}T14:30:00",
     "scope": ["DC-FW-01", "DC-NORTH"], "owner": "NetOps-Security",
     "risk": "low", "outcome": "applied; old rule 220 left in place, now matching deny"},
    {"change_id": "CHG-2033", "title": "Provider NorthLink planned fibre maintenance BR-WEST ring",
     "window_start": f"{DEMO_DAY}T11:00:00", "window_end": f"{DEMO_DAY}T13:00:00",
     "scope": ["CIR-5210", "BR-WEST"], "owner": "NorthLink-Change",
     "risk": "medium", "outcome": "completed 12:41"},
]

# What each site is talking about on the demo day (for affected-path building)
UPLINK_IF: dict[str, str] = {   # site -> branch router WAN interface
    "BR-EAST": "Gi0/0/1",
    "BR-WEST": "Gi0/0/1",
}
BRANCH_ROUTER: dict[str, str] = {
    "BR-EAST": "BR-EAST-RTR-01",
    "BR-WEST": "BR-WEST-RTR-01",
    "DC-NORTH": "DC-CORE-01",
}
