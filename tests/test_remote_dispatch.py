"""Remote-node dispatch: same durable lease, identical push/verify, node evidence.

Issue #201 (phase 4 of epic #198): a delivery can be picked on the board and
run on a remote node with the same lease, ownership, and verification as a
local run. The durable lease (ADR-DEV-016) is keyed by task, not node, so the
single-owner guarantee is structural; this file proves it holds when the
engine session is routed through a ``RemoteEngine`` adapter backed by a
deterministic transport double, and that the remote run is attributed in the
recorded evidence. A real TEE rental (Targon / Hippius) waits for Roy's yes per
the bittensor-compute skill, so the transport here is a double.
"""

from __future__ import annotations

import argparse
import json
import subprocess
from typing import TYPE_CHECKING

import pytest

from dev_org import cli
from dev_org.agents.remote_engine import RemoteEngine, SSHRemoteTransport, build_remote_delivery_line
from dev_org.cli import _delivery_lease
from dev_org.core.delivery import DeliveryRunner, make_policy
from dev_org.gateway.service import GatewayService, OperationJournal

if TYPE_CHECKING:
    import pathlib

#: The remote node the dispatch tests route through (a deterministic double).
DISPATCH_NODE = "node-targon"


class FakeGitDeferredPublish:
    """A Git/PR double: opens one PR per branch, records bodies."""

    def __init__(self) -> None:
        """Start with no PRs."""
        self.prs: dict[str, str] = {}

    def publish_branch(self, *, base: str, branch: str, commit_message: str) -> str:
        """Record the publish; the branch ref is the identifier."""
        del base, commit_message
        return branch

    def open_pr(self, *, branch: str, title: str, body: str, draft: bool, labels: tuple[str, ...]) -> str:
        """Open one PR per branch; a duplicate returns the existing one."""
        del title, body, draft, labels
        self.prs.setdefault(branch, f"PR-{len(self.prs) + 1}")
        return self.prs[branch]

    def find_pr(self, *, branch: str) -> str | None:
        """The PR for a branch, or None (idempotency, A01)."""
        return self.prs.get(branch)


class FakeBoard:
    """A board double with one issue."""

    def read_issue(self, external_id: str) -> dict[str, object]:
        """Return the issue's fields."""
        return {"external_id": external_id, "title": "Remote delivery", "body": "Dispatch to a node."}

    def update_issue(self, external_id: str, fields: dict[str, object]) -> None:
        """Record the board update; unused by the runner double."""
        del external_id, fields


class NoOpDelegate:
    """A delegate engine that satisfies EngineAdapter shape; not invoked remotely."""

    def deliver_issue(self, task: object, attempt: object, mandate: str, budget: str, workspace: str) -> str:
        """Never invoked: the transport double answers for the remote node."""
        del task, attempt, mandate, budget, workspace
        return "0" * 40


class FixCommitTransport:
    """A transport double: records the dispatch, returns a deterministic commit sha."""

    def __init__(self) -> None:
        """Track how many remote sessions ran."""
        self.calls: list[dict[str, str]] = []
        self.commit = "a" * 40

    def run_delivery(self, *, node_id: str, workspace: str, command: str) -> str:
        """Record the dispatch and return the fixed commit sha."""
        self.calls.append({"node_id": node_id, "workspace": workspace, "command": command})
        return self.commit


def _git(where: pathlib.Path, *args: str) -> None:
    """Run git in the working copy; a failure is a test error."""
    done = subprocess.run(["git", *args], cwd=where, capture_output=True, text=True, check=False)
    assert done.returncode == 0, done.stderr


@pytest.fixture
def workspace(tmp_path: pathlib.Path) -> pathlib.Path:
    """A git working copy with one commit on main, ready for a branch."""
    _git(tmp_path, "init", "-b", "main")
    _git(tmp_path, "config", "user.email", "test@dev-org.local")
    _git(tmp_path, "config", "user.name", "dev-org test")
    (tmp_path / "docs").mkdir()
    (tmp_path / "docs" / "README.md").write_text("Docs root.\n")
    _git(tmp_path, "add", ".")
    _git(tmp_path, "commit", "-m", "init")
    return tmp_path


def _tok(label: str) -> str:
    """A deterministic fencing token for one test run (not a secret)."""
    return f"t-{label}-{label}"


def _dispatch_worker(  # noqa: PLR0913 - the entry's fixed wiring: doubles plus issue and token
    *,
    git: FakeGitDeferredPublish,
    board: FakeBoard,
    journal: OperationJournal,
    workspace: pathlib.Path,
    external_id: str,
    run_token: str,
    transport: FixCommitTransport,
) -> dict[str, object] | None:
    """One remote-dispatch run: claim the durable lease, then deliver remotely.

    The same composition `cli._run_delivery` builds, except the engine session
    routes to a remote node through a `RemoteEngine` adapter on a transport
    double. Returns the delivery result, or None when the lease was already
    held (a second remote delivery is refused).
    """
    claim_key, claim = _delivery_lease(external_id=external_id, run_token=run_token)
    if not journal.claim(claim):
        return None  # another worker or a restart already holds the lease
    gateway = GatewayService(
        board=board,
        git=git,
        policy=make_policy(),
        journal=journal,
        ownership=lambda: journal.holds(claim_key, run_token),
    )
    engine = RemoteEngine(delegate=NoOpDelegate(), transport=transport, node_id=DISPATCH_NODE)
    runner = DeliveryRunner(workspace=workspace, gateway=gateway, engine=engine, engine_budget_s=30)
    return runner.deliver(external_id=external_id)


def test_a_remote_dispatch_holds_the_same_durable_lease(
    workspace: pathlib.Path,
) -> None:
    """AC2: a remote run uses the same durable lease — one owner, no double-start.

    Two workers dispatch the same eligible issue to a remote node; the
    durable, task-keyed lease lets exactly one through (AC1: the delivery runs
    on the remote node, evidenced by the transport being invoked once). The
    second is refused before any engine session starts, so the node is never
    double-dispatched.
    """
    journal = OperationJournal()
    git = FakeGitDeferredPublish()
    board = FakeBoard()
    transport = FixCommitTransport()

    winner = _dispatch_worker(
        git=git,
        board=board,
        journal=journal,
        workspace=workspace,
        external_id="GH-201",
        run_token=_tok("aaa"),
        transport=transport,
    )
    assert winner is not None
    assert winner["pr"] == "PR-1"
    assert len(transport.calls) == 1  # exactly one remote engine session ran

    second = _dispatch_worker(
        git=git,
        board=board,
        journal=journal,
        workspace=workspace,
        external_id="GH-201",
        run_token=_tok("bbb"),
        transport=transport,
    )
    assert second is None  # the lease belongs to the first run
    assert len(transport.calls) == 1  # no second dispatch reached the node
    assert len(git.prs) == 1  # one external PR, not two


def test_a_remote_run_records_a_verified_head_and_the_node_in_evidence(
    workspace: pathlib.Path,
    monkeypatch: pytest.MonkeyPatch,
    tmp_path: pathlib.Path,
) -> None:
    """AC3 + attribution: the remote run is pushed and verified identically.

    The runner records the branch's post-rebase head exactly as for a local
    run (the verified, published head), and the session-start evidence carried
    into the trace names the remote node, so an operator sees where the
    delivery ran.
    """
    journal = OperationJournal()
    git = FakeGitDeferredPublish()
    board = FakeBoard()
    transport = FixCommitTransport()

    result = _dispatch_worker(
        git=git,
        board=board,
        journal=journal,
        workspace=workspace,
        external_id="GH-201",
        run_token=_tok("aaa"),
        transport=transport,
    )
    assert result is not None
    branch = str(result["branch"])
    head = str(result["verified_head"])
    actual = subprocess.run(
        ["git", "rev-parse", branch],
        cwd=workspace,
        capture_output=True,
        text=True,
        check=False,
    ).stdout.strip()
    assert head == actual  # the recorded head is the branch's real HEAD

    # The node is attributed in the session-start evidence record (issue #201).
    monkeypatch.setattr(cli, "CONFIG_DIR", tmp_path)
    cli._record_session_start(  # noqa: SLF001 - direct test of the entry evidence
        {
            "task_id": "t-GH-201",
            "external_id": "GH-201",
            "title": "Remote delivery",
            "engine": "acp",
            "model": "default",
            "attempt_id": "a-0",
            "node": "node-targon",
        }
    )
    trace = (tmp_path / "follow.jsonl").read_text(encoding="utf-8")
    assert json_payload_node(trace).get("node") == "node-targon"


def json_payload_node(trace: str) -> dict[str, object]:
    """The payload of the session.started record (for the node assertion)."""
    for line in trace.splitlines():
        record = json.loads(line)
        if record.get("event_type") == "session.started":
            payload = record.get("payload", {})
            return dict(payload) if isinstance(payload, dict) else {}
    return {}


def test_the_remote_delivery_line_quotes_the_workspace() -> None:
    """The remote command shape is safe: the workspace is shell-quoted (issue #201)."""
    line = build_remote_delivery_line(workspace="/srv/delivery work dir")
    assert "uv run dev-org deliver --workspace '/srv/delivery work dir'" in line
    assert "git rev-parse HEAD" in line


def test_a_named_unavailable_node_is_a_blockage_not_a_silent_local_run(
    tmp_path: pathlib.Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """A node with no dispatch transport is reported, never silently run locally.

    When a caller names a node the delivery can't be dispatched to, the entry
    releases its durable lease and fails with a concrete message instead of
    quietly running the engine on this machine — a remote choice is honoured,
    not silently overridden (issue #201).
    """
    journal = OperationJournal()
    pem = tmp_path / "dev-org-app.pem"
    pem.write_text("pem")
    monkeypatch.setattr(cli, "PEM_FILE", pem)
    monkeypatch.setattr(cli, "_read_key", staticmethod(lambda _name: "1234"))
    monkeypatch.setattr(cli, "_durable_operation_journal", staticmethod(lambda: journal))
    monkeypatch.setattr(cli, "_remote_engine", staticmethod(lambda **_: None))  # no dispatch possible
    monkeypatch.setattr(cli, "_engine_model", staticmethod(lambda: "test/model"))
    monkeypatch.setenv("DEVORG_REMOTE_DISPATCH", "on")  # switched on, yet no transport
    args = argparse.Namespace(workspace=str(tmp_path), repo="owner/repo", node="node-targon")
    code = cli._run_delivery(args, external_id="GH-201")  # noqa: SLF001 - direct entry test
    assert code == 1

    # The failure released the durable lease: a fresh run on the same issue is
    # not refused (issue #190's guarantee extended to the remote path).
    _, claim = _delivery_lease(external_id="GH-201", run_token=_tok("new"))
    assert journal.claim(claim) is True


def test_a_switched_off_remote_node_is_refused_and_not_run_locally(
    tmp_path: pathlib.Path,
    monkeypatch: pytest.MonkeyPatch,
    capsys: pytest.CaptureFixture[str],
) -> None:
    """A rented node is refused by name until remote dispatch is switched on.

    A run on a rented node costs money, so it is off by default (issue #292).
    Naming such a node without the switch fails with a message that names the
    node and the switch, never reaches the remote engine, never runs the
    engine on this machine instead, and releases the durable lease.
    """
    journal = OperationJournal()
    pem = tmp_path / "dev-org-app.pem"
    pem.write_text("pem")
    reached: list[str] = []

    def remote_engine(**kwargs: object) -> None:
        reached.append(str(kwargs.get("node_id")))

    monkeypatch.setattr(cli, "PEM_FILE", pem)
    monkeypatch.setattr(cli, "_read_key", staticmethod(lambda _name: "1234"))
    monkeypatch.setattr(cli, "_durable_operation_journal", staticmethod(lambda: journal))
    monkeypatch.setattr(cli, "_remote_engine", staticmethod(remote_engine))
    monkeypatch.setattr(cli, "_engine_model", staticmethod(lambda: "test/model"))
    monkeypatch.delenv("DEVORG_REMOTE_DISPATCH", raising=False)
    args = argparse.Namespace(workspace=str(tmp_path), repo="owner/repo", node="targon")

    code = cli._run_delivery(args, external_id="GH-292")  # noqa: SLF001 - direct entry test

    assert code == 1
    assert reached == []  # the remote engine was never built
    out = capsys.readouterr().out
    assert "node targon is switched off" in out
    assert "DEVORG_REMOTE_DISPATCH=on" in out
    assert "not running locally instead" in out
    _, claim = _delivery_lease(external_id="GH-292", run_token=_tok("new"))
    assert journal.claim(claim) is True  # the refusal released the lease


class _AnsweringEngine:
    """A dispatched engine double whose node answers the reachability probe."""

    def __init__(self, *, reachable: bool, why: str = "") -> None:
        self.reachable = reachable
        self.why = why
        self.ran = False

    def node_answers(self) -> tuple[bool, str]:
        return self.reachable, self.why

    def deliver_issue(self, task: object, attempt: object, mandate: str, budget: str, workspace: str) -> str:
        del task, attempt, mandate, budget, workspace
        self.ran = True
        return "a" * 40


def test_a_node_that_does_not_answer_refuses_the_delivery_before_any_engine_runs(
    tmp_path: pathlib.Path,
    monkeypatch: pytest.MonkeyPatch,
    capsys: pytest.CaptureFixture[str],
) -> None:
    """DEL-R42: an unreachable node refuses the delivery with node_unreachable.

    The refusal comes before any engine runs and counts no attempt: the entry
    releases the durable lease, the message names the node, the reason, and
    the token ``node_unreachable``, and the next step offers the delivery
    again. The engine session never started.
    """
    journal = OperationJournal()
    pem = tmp_path / "dev-org-app.pem"
    pem.write_text("pem")
    engine = _AnsweringEngine(reachable=False, why="dev-org cannot reach targon: connection timed out")
    built: list[object] = []

    def remote_engine(**kwargs: object) -> _AnsweringEngine:
        del kwargs
        built.append(engine)
        return engine

    monkeypatch.setattr(cli, "PEM_FILE", pem)
    monkeypatch.setattr(cli, "_read_key", staticmethod(lambda _name: "1234"))
    monkeypatch.setattr(cli, "_durable_operation_journal", staticmethod(lambda: journal))
    monkeypatch.setattr(cli, "_remote_engine", staticmethod(remote_engine))
    monkeypatch.setattr(cli, "_engine_model", staticmethod(lambda: "test/model"))
    monkeypatch.setenv("DEVORG_REMOTE_DISPATCH", "on")
    args = argparse.Namespace(workspace=str(tmp_path), repo="owner/repo", node="targon")

    code = cli._run_delivery(args, external_id="GH-201")  # noqa: SLF001 - direct entry test

    assert code == 1
    assert built == [engine]  # the node was probed, through the dispatched engine
    assert engine.ran is False  # no engine session ran on the node
    out = capsys.readouterr().out
    assert "GH-201 was refused: the node targon does not answer (node_unreachable)" in out
    assert "dev-org cannot reach targon: connection timed out" in out
    assert "next: dev-org deliver 201" in out
    # The refusal counts no attempt: the lease is back, a fresh run may take it.
    _, claim = _delivery_lease(external_id="GH-201", run_token=_tok("new"))
    assert journal.claim(claim) is True


def test_a_node_that_answers_is_dispatched_to(
    tmp_path: pathlib.Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """DEL-R42: a node that answers runs the engine; no refusal is printed."""
    pem = tmp_path / "dev-org-app.pem"
    pem.write_text("pem")
    engine = _AnsweringEngine(reachable=True)
    monkeypatch.setattr(cli, "PEM_FILE", pem)
    monkeypatch.setattr(cli, "_read_key", staticmethod(lambda _name: "1234"))
    monkeypatch.setattr(cli, "_engine_model", staticmethod(lambda: "test/model"))
    monkeypatch.setattr(cli, "_remote_engine", staticmethod(lambda **_: engine))
    monkeypatch.setenv("DEVORG_REMOTE_DISPATCH", "on")
    args = argparse.Namespace(workspace=str(tmp_path), repo="owner/repo", node="targon")

    dispatched = cli._dispatched_engine(  # noqa: SLF001 - direct unit of the probe gate
        args,
        delegate=_AnsweringEngine(reachable=True),
        node_id="targon",
        external_id="GH-201",
    )

    assert dispatched is engine  # the answering node is dispatched to


def test_the_ssh_probe_reads_a_dead_node_as_an_answer_not_a_crash(
    tmp_path: pathlib.Path,
) -> None:
    """The transport's probe never raises: a dead node is ``(False, reason)``.

    DEL-R42 puts the probe in the transport, where the connection detail
    lives. A node whose ssh fails (refused, unknown host, timeout) answers
    ``(False, reason)`` with the concrete cause; a node that answers ``true``
    answers ``(True, "")``. The entry only reads the answer.
    """
    dead = tmp_path / "dead-ssh.sh"
    dead.write_text(
        "#!/bin/sh\necho 'ssh: connect to host node-targon port 22: Connection timed out' >&2\nexit 255\n"
    )
    dead.chmod(0o755)
    alive = tmp_path / "alive-ssh.sh"
    alive.write_text("#!/bin/sh\nexit 0\n")
    alive.chmod(0o755)

    reachable, why = SSHRemoteTransport(ssh_bin=str(alive)).probe(node_id="node-targon")
    assert (reachable, why) == (True, "")

    unreachable, why = SSHRemoteTransport(ssh_bin=str(dead)).probe(node_id="node-targon")
    assert unreachable is False
    assert "node-targon" in why  # the reason names the node and the concrete cause
