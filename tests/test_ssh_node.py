"""Issue #1729: worker machines the one loop reaches over ssh."""

from __future__ import annotations

import os
import subprocess
from typing import TYPE_CHECKING, Any

import pytest
from tests.test_board_loop import issue as board_issue

from dev_org.adapters.agents.ssh import NodeLanes
from dev_org.adapters.agents.ssh import node as ssh_node
from dev_org.adapters.agents.ssh.node import SshNode, SshNodeError
from dev_org.core.board.loop.board_loop import BoardLoop
from dev_org.core.delivery.steps.delivery.messages import delivery_trailers, node_trailers
from dev_org.entries.commands.work import node_work_wiring

if TYPE_CHECKING:
    from pathlib import Path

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


def _fake_ssh(bin_dir: Path, *, answers: bool) -> None:
    """An ``ssh`` that runs the remote line in this machine's shell, or never answers."""
    body = 'for a; do last="$a"; done; exec sh -c "$last"\n' if answers else "exit 255\n"
    script = bin_dir / "ssh"
    script.write_text("#!/bin/sh\n" + body)
    script.chmod(0o755)


def _git(*args: str, cwd: Path) -> str:
    done = subprocess.run(["git", *args], cwd=cwd, capture_output=True, text=True, check=True)
    return done.stdout.strip()


def _issue(number: str) -> Any:
    return board_issue(number)


def test_the_loop_runs_a_delivery_through_a_fake_ssh_node(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    bin_dir = tmp_path / "bin"
    bin_dir.mkdir()
    _fake_ssh(bin_dir, answers=True)
    monkeypatch.setenv("PATH", f"{bin_dir}:{os.environ['PATH']}")
    origin = tmp_path / "origin.git"
    _git("init", "--bare", "-q", str(origin), cwd=tmp_path)
    home = tmp_path / "home-checkout"
    _git("clone", "-q", str(origin), str(home), cwd=tmp_path)
    _git("config", "user.email", "n@example.org", cwd=home)
    _git("config", "user.name", "node", cwd=home)
    _git("commit", "-q", "--allow-empty", "-m", "first", cwd=home)
    _git("push", "-q", "origin", "HEAD", cwd=home)
    command = (
        'git worktree add -q -b "delivery/$DEV_ORG_ISSUE" "wt-$DEV_ORG_ISSUE" && cd "wt-$DEV_ORG_ISSUE"'
        ' && echo engine > built.txt && git add built.txt && git commit -qm "feat: built"'
        ' && git push -q origin "delivery/$DEV_ORG_ISSUE" && pwd'
    )
    events: list[tuple[str, dict[str, object]]] = []
    settings_file = tmp_path / "config.toml"
    settings_file.write_text(f'[nodes.home]\nkind = "ssh"\nhost = "home"\nlanes = 1\ncheckout = "{home}"\n')
    lanes, width = node_work_wiring.with_nodes(
        lambda _issue: "local",
        local_lanes=0,
        on_event=lambda kind, payload: events.append((kind, payload)),
        settings_file=settings_file,
        command=command,
    )
    assert width == 1
    loop = BoardLoop(fetch=lambda: [_issue("7")], deliver=lanes, on_event=lambda k, p: events.append((k, p)))
    assert loop.run_once() is not None
    pushed = _git("--git-dir", str(origin), "log", "-1", "--format=%an", "delivery/7", cwd=tmp_path)
    assert pushed == "node"
    assert ("node.started", {"issue": "7", "node": "home"}) in events
    assert (home / "wt-7" / "built.txt").exists()


def test_a_silent_node_gets_no_work_and_its_delivery_is_handed_back(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    bin_dir = tmp_path / "bin"
    bin_dir.mkdir()
    _fake_ssh(bin_dir, answers=False)
    monkeypatch.setenv("PATH", f"{bin_dir}:{os.environ['PATH']}")
    events: list[tuple[str, dict[str, object]]] = []
    local_runs: list[str] = []

    def run_here(chosen: Any) -> str:
        local_runs.append(chosen.external_id)
        return "local"

    home = SshNode(name="home", host="home", lanes=1, checkout=str(tmp_path))
    lanes = NodeLanes(
        local=run_here,
        local_lanes=1,
        nodes=[home],
        command="true",
        on_event=lambda kind, payload: events.append((kind, payload)),
    )
    # A delivery was running on the node when it went quiet.
    lanes.running["5"] = "home"
    loop = BoardLoop(fetch=lambda: [_issue("8")], deliver=lanes, on_event=lambda k, p: events.append((k, p)))
    assert loop.run_once() is not None
    assert local_runs == ["8"]
    assert ("node.lost", {"event": "node.lost", "issue": "5", "node": "home"}) in events
    assert lanes.busy() == {}
    assert lanes.lanes == 2
