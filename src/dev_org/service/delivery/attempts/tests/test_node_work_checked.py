"""The hub checks a rented node's work before anything is pushed (DEL-R57, issue #6839).

A fake node stands in for the rented machine: a git repository beside the
hub's working copy, reached through the real remote engine with a transport
that runs no ssh. The delivery runner then runs as it does live, pushing to
a bare repository that plays GitHub, so a refused push is seen there.
"""

from __future__ import annotations

import argparse
import pathlib
import subprocess

import pytest

from dev_org.adapters.agents.remote_engine import RemoteEngine
from dev_org.core.delivery.steps.delivery import DeliveryRunner
from dev_org.core.delivery.steps.delivery.tests.test_delivery import FakeBoard, FakeGateway, FakeGit
from dev_org.model.contracts.delivery_error import DeliveryError
from dev_org.service.delivery.attempts import dispatch, node_work, run


def _git(where: pathlib.Path, *args: str) -> str:
    done = subprocess.run(["git", "-C", str(where), *args], capture_output=True, text=True, check=True)
    return done.stdout.strip()


def _identity(where: pathlib.Path) -> None:
    _git(where, "config", "user.email", "test@dev-org.local")
    _git(where, "config", "user.name", "dev-org test")


def _commit(
    where: pathlib.Path, name: str, text: str, subject: str = "docs: Prove the end-to-end delivery"
) -> str:
    (where / name).parent.mkdir(parents=True, exist_ok=True)
    (where / name).write_text(text)
    _git(where, "add", name)
    _git(where, "commit", "-q", "-m", subject)
    return _git(where, "rev-parse", "HEAD")


@pytest.fixture
def hub(tmp_path: pathlib.Path) -> pathlib.Path:
    """The hub's working copy, cloned from a bare repository that plays GitHub."""
    seed = tmp_path / "seed"
    seed.mkdir()
    _git(seed, "init", "-q", "-b", "main")
    _identity(seed)
    _commit(seed, "docs/README.md", "Docs root.\n")
    _git(tmp_path, "clone", "-q", "--bare", str(seed), "origin.git")
    _git(tmp_path, "clone", "-q", str(tmp_path / "origin.git"), "hub")
    _identity(tmp_path / "hub")
    return tmp_path / "hub"


def _other_base(node: pathlib.Path) -> None:
    """Merge a history of the node's own, from another base, into its branch."""
    branch = _git(node, "rev-parse", "--abbrev-ref", "HEAD")
    _git(node, "checkout", "-q", "--orphan", "elsewhere")
    _git(node, "rm", "-q", "-rf", ".")
    _commit(node, "foreign.md", "Not from the attempt's base.\n")
    _git(node, "checkout", "-q", branch)
    _git(node, "merge", "-q", "--allow-unrelated-histories", "-m", "docs: merge", "elsewhere")


class FakeNode:
    """A rented node: clones the hub's branch, commits, and says where its head is."""

    def __init__(self, root: pathlib.Path, *, other_base: bool) -> None:
        """Keep the node's folder, and whether it builds on another base."""
        self.root = root
        self.other_base = other_base

    def run_delivery(self, *, node_id: str, workspace: str, command: str, stop_command: str) -> str:
        """Do the node's work on a clone of the hub's branch; return its head."""
        del node_id, command, stop_command
        _git(pathlib.Path(workspace).parent, "clone", "-q", workspace, str(self.root))
        _identity(self.root)
        if self.other_base:
            _other_base(self.root)
        return _commit(self.root, "docs/delivery-proof.md", "Proof of a real delivery.\n")

    def fetch_source(self, *, node_id: str, workspace: str) -> str:
        """The node's repository, which the hub fetches from."""
        del node_id, workspace
        return str(self.root)


def _runner(hub: pathlib.Path, node: FakeNode) -> DeliveryRunner:
    remote = RemoteEngine(delegate=object(), transport=node, node_id="rented-1")
    gateway = FakeGateway(board=FakeBoard(title="Improve the docs"), git=FakeGit())
    return DeliveryRunner(
        workspace=hub,
        gateway=gateway,
        engine=node_work.CheckedNodeEngine(remote, "rented-1"),
        engine_budget_s=600,
        verify_commands=(),
        verify_budget_s=300,
        event_sink=lambda _record: None,
    )


def _pushed_branches(hub: pathlib.Path) -> list[str]:
    listed = _git(hub, "ls-remote", "--heads", "origin").splitlines()
    return [line.split("refs/heads/")[1] for line in listed if "refs/heads/main" not in line]


def test_a_node_commit_on_another_base_is_never_pushed(hub: pathlib.Path) -> None:
    """AC1-3: work from another base ends the attempt naming the check; nothing is pushed; it is kept."""
    runner = _runner(hub, FakeNode(hub.parent / "node", other_base=True))

    with pytest.raises(DeliveryError, match=node_work.FROM_BASE):
        runner.deliver(external_id="GH-77")

    assert _pushed_branches(hub) == []
    kept = _git(hub, "log", "--all", "--format=%s")
    assert "docs: Prove the end-to-end delivery" in kept


def test_clean_node_work_passes_the_check_and_is_pushed(hub: pathlib.Path) -> None:
    """The control: a node that builds on the attempt's base gets its work pushed."""
    runner = _runner(hub, FakeNode(hub.parent / "node", other_base=False))

    runner.deliver(external_id="GH-77")

    assert len(_pushed_branches(hub)) == 1


def test_a_head_that_left_the_base_is_refused(hub: pathlib.Path) -> None:
    """A head that does not descend from the base fails ``from_base`` even without a fast-forward guard."""
    base = _git(hub, "rev-parse", "HEAD")
    _git(hub, "checkout", "-q", "--orphan", "elsewhere")
    _commit(hub, "foreign.md", "Elsewhere.\n")

    with pytest.raises(node_work.NodeWorkRefusedError) as refused:
        node_work.check_node_work(str(hub), base, "rented-1")

    assert refused.value.check == node_work.FROM_BASE


@pytest.mark.parametrize("target", ["/etc/passwd", "../../outside"])
def test_a_link_out_of_the_working_copy_is_refused(hub: pathlib.Path, target: str) -> None:
    """A commit that adds a link pointing out of the working copy fails ``inside_working_copy``."""
    base = _git(hub, "rev-parse", "HEAD")
    (hub / "docs" / "out").symlink_to(target)
    _git(hub, "add", "docs/out")
    _git(hub, "commit", "-q", "-m", "docs: link out")

    with pytest.raises(node_work.NodeWorkRefusedError) as refused:
        node_work.check_node_work(str(hub), base, "rented-1")

    assert refused.value.check == node_work.INSIDE_WORKING_COPY


def test_a_link_inside_the_working_copy_passes(hub: pathlib.Path) -> None:
    """A link to a file in the working copy is ordinary work."""
    base = _git(hub, "rev-parse", "HEAD")
    (hub / "docs" / "same").symlink_to("README.md")
    _git(hub, "add", "docs/same")
    _git(hub, "commit", "-q", "-m", "docs: link in")

    node_work.check_node_work(str(hub), base, "rented-1")


def test_the_live_path_checks_every_rented_node_engine(monkeypatch: pytest.MonkeyPatch) -> None:
    """The live delivery wraps the engine it sends to a rented node in the hub's check."""
    node_engine = object()
    monkeypatch.setattr(dispatch, "_dispatched_engine", lambda *_a, **_k: node_engine)

    engine = run.engine_on_node(argparse.Namespace(), object(), "rented-1")

    assert isinstance(engine, node_work.CheckedNodeEngine)
    assert engine.engine is node_engine
    assert engine.node_id == "rented-1"


def test_a_node_that_cannot_be_reached_gives_no_engine(monkeypatch: pytest.MonkeyPatch) -> None:
    """A node the hub cannot send to gives nothing, never a local engine in its place."""
    monkeypatch.setattr(dispatch, "_dispatched_engine", lambda *_a, **_k: None)

    assert run.engine_on_node(argparse.Namespace(), object(), "rented-1") is None
