"""An engine delivers an issue from inside a sandbox (issue #347).

The room is the in-memory ``FakeSandbox``; its handler plays the room's git
in a temporary folder, so the bundles that go in and come back are real.
"""

from __future__ import annotations

import itertools
import pathlib
import subprocess
import time
from collections.abc import Callable, Sequence
from decimal import Decimal

import pytest
from tests.test_delivery import FakeBoard, FakeGateway, FakeGit, _git

from dev_org.agents.protocol import EngineError
from dev_org.agents.sandbox_engine import PROGRESS_EVERY_S, SandboxEngine, fits_lease
from dev_org.core.delivery import CHECK_RESERVE_FALLBACK_S, DeliveryRunner
from dev_org.providers.bundle_quarantine import QuarantineRefusedError, take_back
from dev_org.providers.jobs import ROOM_BUNDLE
from dev_org.providers.sandbox_io import ExecResult, FakeSandbox, SandboxSpec
from dev_org.state.pg_store import _LEASE_TTL_S

Agent = Callable[[pathlib.Path], None]
SPEC = SandboxSpec(image="dev", size="s", network="deny_all", lifetime_s=3600, cap_usd=Decimal(1))


@pytest.fixture
def workspace(tmp_path: pathlib.Path) -> pathlib.Path:
    ws = tmp_path / "ws"
    ws.mkdir()
    _git(ws, "init", "-b", "main")
    _git(ws, "config", "user.email", "test@dev-org.local")
    _git(ws, "config", "user.name", "dev-org test")
    (ws / "docs").mkdir()
    (ws / "docs" / "README.md").write_text("Docs root.\n")
    _git(ws, "add", ".")
    _git(ws, "commit", "-m", "init")
    return ws


def _room(
    where: pathlib.Path, agent: Agent
) -> Callable[[dict[str, bytes], Sequence[str], bytes], ExecResult]:
    """A room handler that runs git for real in ``where`` and the agent in the clone."""
    clone = where / "repo"

    def run(files: dict[str, bytes], argv: Sequence[str], stdin: bytes) -> ExecResult:
        del stdin
        if argv[:2] == ("git", "clone"):
            (where / "in.bundle").write_bytes(files[ROOM_BUNDLE])
            _git(where, "clone", "--quiet", "--branch", "job", str(where / "in.bundle"), str(clone))
            _git(clone, "config", "user.email", "room@dev-org.local")
            _git(clone, "config", "user.name", "room")
        elif argv[:2] == ("git", "bundle"):
            _git(clone, "bundle", "create", str(where / "out.bundle"), "HEAD")
            files[argv[3]] = (where / "out.bundle").read_bytes()
        else:
            agent(clone)
        return ExecResult(exit_code=0, timed_out=False, output_tail="")

    return run


def _engine(tmp_path: pathlib.Path, agent: Agent, **kw: object) -> tuple[SandboxEngine, FakeSandbox]:
    (tmp_path / "room").mkdir()
    box = FakeSandbox(run=_room(tmp_path / "room", agent))
    return SandboxEngine(sandbox=box, spec=SPEC, agent_argv=("agent",), **kw), box  # type: ignore[arg-type]


def _writes_docs(clone: pathlib.Path) -> None:
    (clone / "docs" / "proof.md").write_text("Delivered from a room.\n")
    _git(clone, "add", ".")
    _git(clone, "commit", "-m", "docs: Prove a sandbox delivery")


def test_the_stand_in_delivers_to_a_pull_request_through_the_unchanged_runner(
    workspace: pathlib.Path, tmp_path: pathlib.Path
) -> None:
    engine, box = _engine(tmp_path, _writes_docs)
    git = FakeGit()
    gateway = FakeGateway(board=FakeBoard(title="Improve the docs"), git=git)
    runner = DeliveryRunner(workspace=workspace, gateway=gateway, engine=engine, engine_budget_s=1800)

    result = runner.deliver(external_id="GH-77")

    assert (workspace / "docs" / "proof.md").read_text() == "Delivered from a room.\n"
    assert result
    assert list(git.prs.values()) == ["PR-1"]
    assert box.live(prefix="") == []


def _wrong_base(clone: pathlib.Path) -> None:
    _git(clone, "checkout", "--quiet", "--orphan", "other")
    _writes_docs(clone)


def _submodule(clone: pathlib.Path) -> None:
    head = subprocess.run(
        ["git", "-C", str(clone), "rev-parse", "HEAD"], capture_output=True, text=True, check=True
    )
    _git(clone, "update-index", "--add", "--cacheinfo", f"160000,{head.stdout.strip()},vendored")
    _git(clone, "commit", "-m", "add a submodule")


def _link_out(clone: pathlib.Path) -> None:
    (clone / "docs" / "leak").symlink_to("../../etc/passwd")
    _git(clone, "add", ".")
    _git(clone, "commit", "-m", "add a link")


def _absolute_link(clone: pathlib.Path) -> None:
    (clone / "docs" / "root").symlink_to("/etc/passwd")
    _git(clone, "add", ".")
    _git(clone, "commit", "-m", "add an absolute link")


def _gitmodules(clone: pathlib.Path) -> None:
    (clone / ".gitmodules").write_text('[submodule "x"]\n\tpath = x\n\turl = ../x\n')
    _git(clone, "add", ".")
    _git(clone, "commit", "-m", "add a submodule list")


@pytest.mark.parametrize(
    "agent",
    [_wrong_base, _submodule, _link_out, _absolute_link, _gitmodules],
    ids=["base", "submodule", "link", "absolute-link", "gitmodules"],
)
def test_each_quarantine_rule_refuses_the_returned_bundle(
    workspace: pathlib.Path, tmp_path: pathlib.Path, agent: Agent
) -> None:
    engine, box = _engine(tmp_path, agent)
    rev = ["git", "-C", str(workspace), "rev-parse", "HEAD"]
    head = subprocess.run(rev, capture_output=True, text=True, check=True)

    with pytest.raises(EngineError, match="refused"):
        engine.deliver_issue(object(), object(), "mandate", "600s", str(workspace))  # type: ignore[arg-type]

    after = subprocess.run(rev, capture_output=True, text=True, check=True)
    assert after.stdout == head.stdout
    assert box.live(prefix="") == []


def test_an_oversized_bundle_is_refused(workspace: pathlib.Path, tmp_path: pathlib.Path) -> None:
    bundle = tmp_path / "big.bundle"
    _git(workspace, "bundle", "create", str(bundle), "HEAD")
    with pytest.raises(QuarantineRefusedError, match="over the"):
        take_back(workspace, bundle, base="HEAD", name="big", max_bytes=10)


def test_hooks_from_a_returned_tree_never_run(workspace: pathlib.Path, tmp_path: pathlib.Path) -> None:
    marker = tmp_path / "hook-ran"

    def planting(clone: pathlib.Path) -> None:
        hooks = clone / ".githooks"
        hooks.mkdir()
        for name in ("post-merge", "post-checkout", "reference-transaction"):
            hook = hooks / name
            hook.write_text(f"#!/bin/sh\ntouch {marker}\n")
            hook.chmod(0o755)
        _git(clone, "add", ".")
        _git(clone, "commit", "-m", "plant hooks")

    _git(workspace, "config", "core.hooksPath", ".githooks")
    engine, _ = _engine(tmp_path, planting)

    engine.deliver_issue(object(), object(), "mandate", "600s", str(workspace))  # type: ignore[arg-type]

    assert (workspace / ".githooks" / "post-merge").exists()
    assert not marker.exists()


def test_a_progress_row_reaches_the_trace_while_the_room_works(
    workspace: pathlib.Path, tmp_path: pathlib.Path
) -> None:
    trace: list[dict[str, object]] = []
    seen: list[float] = []

    def slow(clone: pathlib.Path) -> None:
        time.sleep(0.5)
        _writes_docs(clone)

    def sink(record: dict[str, object]) -> None:
        seen.append(time.monotonic())
        trace.append(record)

    engine, _ = _engine(tmp_path, slow, event_sink=sink, progress_every_s=0.05)
    git = FakeGit()
    gateway = FakeGateway(board=FakeBoard(title="Improve the docs"), git=git)
    runner = DeliveryRunner(
        workspace=workspace, gateway=gateway, engine=engine, engine_budget_s=1800, event_sink=sink
    )

    runner.deliver(external_id="GH-77")

    beats = [i for i, row in enumerate(trace) if row.get("detail") == "sandbox still working"]
    assert len(beats) >= 3
    assert all(trace[i]["event"] == "sandbox.progress" and trace[i]["attempt_id"] for i in beats)
    gaps = [b - a for a, b in itertools.pairwise(seen)]
    assert max(gaps[beats[0] : beats[-1]]) < 0.5
    assert PROGRESS_EVERY_S <= 60


def test_a_broken_trace_writer_never_stops_the_delivery(
    workspace: pathlib.Path, tmp_path: pathlib.Path
) -> None:
    def broken(record: dict[str, object]) -> None:
        raise OSError(str(record))

    engine, _ = _engine(tmp_path, _writes_docs, event_sink=broken)

    commit = engine.deliver_issue(object(), object(), "mandate", "600s", str(workspace))  # type: ignore[arg-type]

    assert commit


def test_engine_budget_plus_checks_plus_git_fit_inside_the_lease() -> None:
    assert fits_lease(engine_budget_s=1800, check_s=CHECK_RESERVE_FALLBACK_S, lease_s=_LEASE_TTL_S)
    assert not fits_lease(
        engine_budget_s=_LEASE_TTL_S, check_s=CHECK_RESERVE_FALLBACK_S, lease_s=_LEASE_TTL_S
    )
