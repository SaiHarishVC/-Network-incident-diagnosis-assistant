"""Tool layer tests: every tool validates arguments and returns expected shapes."""
import pytest

from tools import network_tools as NT
from tools.network_tools import ToolInputError


def test_get_topology_br_east():
    topo = NT.get_topology("BR-EAST")
    assert topo["site"] == "BR-EAST"
    assert "BR-EAST-RTR-01" in topo["devices"]
    circuits = [c["circuit"] for c in topo["wan_circuits"]]
    assert "CIR-4471" in circuits
    assert any("fibre degrade" in c["last_known_status"]
               for c in topo["wan_circuits"] if c["circuit"] == "CIR-4471")


def test_get_topology_unknown_site_rejected():
    with pytest.raises(ToolInputError):
        NT.get_topology("BR-MOON")


def test_get_device_logs_range_and_filter():
    r = NT.get_device_logs("BR-EAST-RTR-01", "10:00-10:10", "UPDOWN")
    assert r["count"] >= 3
    assert all("10:02" in line["ts"] or "10:0" in line["ts"] for line in r["lines"])
    assert all("UPDOWN" in line["message"] for line in r["lines"])


def test_get_device_logs_unknown_device_rejected():
    with pytest.raises(ToolInputError):
        NT.get_device_logs("NOT-A-DEVICE", "10:00-10:10")


def test_get_device_logs_bad_range_rejected():
    with pytest.raises(ToolInputError):
        NT.get_device_logs("BR-EAST-RTR-01", "25:99-30:00")
    with pytest.raises(ToolInputError):
        NT.get_device_logs("BR-EAST-RTR-01", "23:00-01:00/9999")  # not parseable


def test_get_device_logs_range_capped_at_24h():
    with pytest.raises(ToolInputError):
        NT.get_device_logs("BR-EAST-RTR-01", "2026-11-24T00:00:00/2026-11-26T00:00:00")


def test_get_interface_stats_flap_evidence():
    s = NT.get_interface_stats("BR-EAST-RTR-01", "Gi0/0/1")
    c = s["counters"]
    assert c["flaps_last_hour"] == 3
    assert c["crc_errors"] == 1284
    assert c["status"] == "down"


def test_get_interface_stats_unknown_interface_rejected():
    with pytest.raises(ToolInputError):
        NT.get_interface_stats("BR-EAST-RTR-01", "Gi9/9/9")


def test_get_routing_state_ospf_down():
    r = NT.get_routing_state("BR-EAST-RTR-01")
    neighbors = r["ospf_neighbors"]
    assert neighbors and neighbors[0]["state"] == "DOWN"
    assert neighbors[0]["device"] == "DC-CORE-01"


def test_get_firewall_logs_deny_flow():
    r = NT.get_firewall_logs("10.44.8.55", "10.10.9.30", "14:00-15:00")
    assert r["count"] == 2
    assert all(f["action"] == "DENY" for f in r["flows"])


def test_get_dhcp_dns_status():
    r = NT.get_dhcp_dns_status("BR-EAST")
    scope = r["dhcp_scopes"][0]
    assert scope["utilisation_pct"] == 97
    assert scope["exhausted"] is False


def test_get_recent_changes_radius_scope():
    r = NT.get_recent_changes("AUTH-RADIUS-01", "09:00-11:00")
    assert r["count"] == 1
    assert r["changes"][0]["change_id"] == "CHG-2041"
    assert "certificate" in r["changes"][0]["title"].lower()


def test_get_recent_changes_device_resolves_to_site_scope():
    # DC-FW-01's site is DC-NORTH which is in CHG-2050's scope
    r = NT.get_recent_changes("DC-FW-01", "13:00-15:00")
    assert r["count"] == 1
    assert r["changes"][0]["change_id"] == "CHG-2050"


def test_all_tools_read_only_names():
    from tools.registry import ALLOWLIST
    for name in ALLOWLIST:
        assert name.startswith("get_"), f"tool {name} is not read-only"
