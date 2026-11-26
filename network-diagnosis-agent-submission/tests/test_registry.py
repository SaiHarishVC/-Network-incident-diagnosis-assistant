"""Registry tests: allow-list enforcement, budgets, audit trail."""
import json
import os

import pytest

from tools.registry import ToolRegistry, ALLOWLIST
from tools.network_tools import ToolInputError
from app.config import LIMITS


def test_allowlist_blocks_unknown_tool(audit_dir):
    reg = ToolRegistry(audit_dir=audit_dir, run_id="t1")
    with pytest.raises(ToolInputError):
        reg.call("delete_database", {"site": "BR-EAST"})


def test_required_args_enforced(audit_dir):
    reg = ToolRegistry(audit_dir=audit_dir, run_id="t2")
    with pytest.raises(ToolInputError):
        reg.call("get_interface_stats", {"device": "BR-EAST-RTR-01"})


def test_forbidden_substrings_in_args(audit_dir):
    reg = ToolRegistry(audit_dir=audit_dir, run_id="t3")
    with pytest.raises(ToolInputError):
        reg.call("get_device_logs",
                 {"device": "BR-EAST-RTR-01; rm -rf /", "range": "10:00-10:10"})


def test_budget_exhaustion(audit_dir):
    reg = ToolRegistry(audit_dir=audit_dir, run_id="t4", max_calls=3)
    for i in range(3):
        reg.call("get_routing_state", {"device": "BR-EAST-RTR-01"})
    with pytest.raises(RuntimeError):
        reg.call("get_routing_state", {"device": "BR-EAST-RTR-01"})
    assert len(reg.calls) == 3


def test_audit_trail_written_and_traceable(audit_dir):
    reg = ToolRegistry(audit_dir=audit_dir, run_id="t5")
    result = reg.call("get_interface_stats",
                      {"device": "BR-EAST-RTR-01", "interface": "Gi0/0/1"})
    assert result["evidence_id"] == "E-1"
    path = reg.audit_path
    assert os.path.exists(path)
    records = [json.loads(line) for line in open(path, encoding="utf-8")]
    assert records[0]["tool"] == "get_interface_stats"
    assert records[0]["ok"] is True
    assert records[0]["id"] == "E-1"


def test_tool_failure_is_contained_and_audited(audit_dir):
    reg = ToolRegistry(audit_dir=audit_dir, run_id="t6")
    result = reg.call("get_interface_stats",
                      {"device": "BR-EAST-RTR-01", "interface": "Gi9/9/9"})
    assert result["ok"] is False
    assert "unknown interface" in result["result"]["error"]
    # next call still works: one bad call does not poison the run
    result2 = reg.call("get_routing_state", {"device": "BR-EAST-RTR-01"})
    assert result2["ok"] is True


def test_every_allowlisted_tool_is_get_only():
    for name, spec in ALLOWLIST.items():
        assert name.startswith("get_")
        assert "required" in spec
