"""Issue #1729: worker machines the one loop reaches over ssh."""

from __future__ import annotations

import subprocess
from typing import Any

import pytest

from dev_org.agents import ssh_node
from dev_org.agents.ssh_node import SshNode, SshNodeError
from dev_org.core.delivery.messages import delivery_trailers, node_trailers

HOME = SshNode(name="home", host="home", lanes=1, checkout="~/dev-org")


def test_settings_name_an_ssh_node() -> None:
    settings = {
        "nodes": {
            "home": {"kind": "ssh", "host": "home", "lanes": 1, "checkout": "~/dev-org"},
            "targon": {"kind": "tee"},
        }
    }
    assert ssh_node.ssh_nodes(settings) == [HOME]


def test_a_node_without_host_is_refused() -> None:
    with pytest.raises(SshNodeError, match="host"):
        ssh_node.ssh_nodes({"nodes": {"home": {"kind": "ssh", "checkout": "x"}}})


def test_probe_waits_ten_seconds_at_most() -> None:
    line = ssh_node.probe_command(HOME)
    assert "ConnectTimeout=10" in line
    assert line[-2:] == ["home", "true"]


def test_probe_timeout_counts_as_unreachable() -> None:
    def slow(*_a: Any, **_k: Any) -> Any:
        raise subprocess.TimeoutExpired(cmd=["ssh"], timeout=11)

    assert ssh_node.reachable(HOME, run=slow) is False


def test_probe_answer_counts_as_reachable() -> None:
    def ok(cmd: list[str], **_k: Any) -> Any:
        return subprocess.CompletedProcess(cmd, 0, "", "")

    assert ssh_node.reachable(HOME, run=ok) is True


def test_local_lanes_fill_before_the_node() -> None:
    plan = ssh_node.plan_lanes(local_lanes=2, busy={"local": 1}, nodes=[HOME], is_reachable=lambda _n: True)
    assert plan.free == ("local", "home")
    assert plan.lost == ()


def test_lost_node_gets_no_work_and_hands_back_its_delivery() -> None:
    plan = ssh_node.plan_lanes(local_lanes=1, busy={"home": 1}, nodes=[HOME], is_reachable=lambda _n: False)
    assert plan.free == ("local",)
    assert plan.lost == ("home",)
    events = ssh_node.handed_back({"GH-1": "home", "GH-2": "local"}, plan.lost)
    assert events == [{"event": "node.lost", "issue": "GH-1", "node": "home"}]


def test_trailer_and_top_rows_name_the_node() -> None:
    assert ssh_node.node_trailer("home") == "Node: home"
    assert ssh_node.node_trailer("") == "Node: local"
    rows = ssh_node.lane_rows(local_lanes=2, busy={"home": 1}, nodes=[HOME])
    assert rows[0].startswith("local")
    assert "1/1 lanes" in rows[1]


def test_delivery_trailers_name_the_node_that_built_it() -> None:
    base = delivery_trailers(issue="1729", attempt="a", engine="e", model="m", session="s")
    assert node_trailers(base, "home") == base + "\nNode: home"
    assert node_trailers(base, None) == base
    assert node_trailers(base, "local") == base
