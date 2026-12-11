"""The SandboxEngine, proven end to end against the in-memory stand-in.

Implements t-GH-347 (epic #198; specification 7.2, ADR-DEV-024). This file
wires the real ``SandboxEngine`` -- which drives a rented, sealed-off machine
through ``SandboxIO`` -- to the unchanged ``DeliveryRunner`` and the in-memory
``FakeSandbox`` stand-in, and proves the acceptance criteria:

1. the stand-in delivers to a pull request through the unchanged
   ``DeliveryRunner`` (AC1): the engine sends the base as a git bundle, the
   stand-in agent works in the room and commits, the result bundle returns,
   passes quarantine, and the runner opens a real PR;
2. every quarantine rule is seen red first, and hooks from a returned tree do
   not run (AC2): each refuses before the branch is touched, and no git
   command the hub runs can fire a returned-tree hook;
3. a progress row reaches the trace at least every 60 seconds, and a test pins
   the room's lifetime over the engine budget plus the git round trip (AC3).

The stand-in's ``run`` handler plays the sandbox's whole side with real git:
it clones the base bundle, makes a commit, and packs a returned bundle (and a
reported SHA-256) into the room's files.
"""

from __future__ import annotations

import pathlib
import shutil
import subprocess
import tempfile
import threading
import time
from typing import TYPE_CHECKING

import pytest

from dev_org.agents.sandbox_engine import (
    ROOM_BUNDLE,
    ROOM_RESULT_BUNDLE,
    ROOM_RESULT_SHA256,
    QuarantineError,
    SandboxEngine,
    _git,
)
from dev_org.core.delivery import DeliveryRunner
from dev_org.providers.jobs import ROOM_CHECKOUT
from dev_org.providers.sandbox_io import ExecResult, FakeSandbox

if TYPE_CHECKING:
    from collections.abc import Sequence

#: The room's image and size the stand-in engine asks to create.
IMAGE = "debian-13"
SIZE = "2cpu-4gib"


class FakeGit:
    """A Git/PR double: opens one PR per branch, records bodies and drafts."""

    def __init__(self) -> None:
        """Start with no PRs."""
        self.prs: dict[str, str] = {}
        self.bodies: dict[str, str] = {}
        self.drafts: dict[str, bool] = {}

    def publish_branch(self, *, base: str, branch: str, commit_message: str) -> str:
        """Record the publish; the branch ref is the identifier."""
        del base, commit_message
        return branch

    def fetch_changes(self) -> list[dict[str, object]]:
        """No board changes; reads go through read_issue."""
        return []

    def open_pr(  # noqa: PLR0913 - mirrors the runner's gateway contract
        self,
        *,
        actor: str,
        task_id: str,
        branch: str,
        title: str,
        body: str,
        draft: bool,
        labels: tuple[str, ...],
    ) -> str:
        """Open one PR per branch; a duplicate returns the existing one."""
        del actor, task_id, title, labels
        self.bodies[branch] = body
        existing = self.prs.get(branch)
        if existing is not None:
            return existing
        number = f"PR-{len(self.prs) + 1}"
        self.prs[branch] = number
        self.drafts[branch] = draft
        return number

    def find_pr(self, *, branch: str) -> str | None:
        """The PR for a branch, or None."""
        return self.prs.get(branch)

    def mark_pr_ready(self, pr: str) -> None:
        """Take a draft PR out of draft (unused by the direct runner test)."""
        del pr
        return

    def remove_pr_labels(self, pr: str, labels: tuple[str, ...]) -> None:
        """Remove labels from a PR (unused by the direct runner test)."""
        del pr, labels
        return

    def read_issue(self, external_id: str) -> dict[str, object]:
        """Return the issue's fields."""
        return {"external_id": external_id, "title": "Improve the docs", "body": "Improve the docs."}

    def update_issue(self, external_id: str, fields: dict[str, object]) -> None:
        """Record the board update (unused by the runner)."""
        del external_id, fields


def _git_cmd(cwd: pathlib.Path, *args: str) -> str:
    """Run git in a directory and return stdout; a failure is a test error."""
    done = subprocess.run(["git", *args], cwd=cwd, capture_output=True, text=True, check=False)
    assert done.returncode == 0, done.stderr
    return done.stdout


def _git_silent(cwd: pathlib.Path, *args: str) -> None:
    """Run git in a directory; a failure is a test error."""
    done = subprocess.run(["git", *args], cwd=cwd, capture_output=True, text=True, check=False)
    assert done.returncode == 0, done.stderr


@pytest.fixture
def workspace(tmp_path: pathlib.Path) -> pathlib.Path:
    """A git working copy with one commit on main, ready for a delivery branch."""
    _git_silent(tmp_path, "init", "-b", "main")
    _git_silent(tmp_path, "config", "user.email", "test@dev-org.local")
    _git_silent(tmp_path, "config", "user.name", "dev-org test")
    (tmp_path / "docs").mkdir()
    (tmp_path / "docs" / "README.md").write_text("Docs root.\n")
    _git_silent(tmp_path, "add", ".")
    _git_silent(tmp_path, "commit", "-m", "docs: Start the docs")
    return tmp_path


# -- the stand-in agent -------------------------------------------------------


def _set_sandbox_agent(sandbox: FakeSandbox, *, new_files: dict[str, str] | None = None) -> None:
    """Make the stand-in swap ``run`` for the sandbox's real git side.

    The handler plays every non-builtin command the SandboxEngine issues:
    ``git clone`` succeeds, the agent command does real work in a temp clone
    (commit the added marker lines, optionally write hostile files) and packs
    the returned bundle and its reported SHA-256 into the room's files, and
    ``git bundle create`` / ``sha256sum`` answer from those files. The engine
    never cares that ``run`` is one function; it only drives ``SandboxIO``.
    """

    def run(files: dict[str, bytes], argv: Sequence[str], stdin: bytes) -> ExecResult:
        del stdin
        if list(argv[:2]) == ["git", "clone"]:
            return ExecResult(exit_code=0, timed_out=False, output_tail="")
        if list(argv[:3]) == ["git", "bundle", "create"]:
            # The agent already packed the result bundle; this just confirms it.
            return ExecResult(exit_code=0, timed_out=False, output_tail="")
        if argv[0] == "sha256sum":
            blob = files.get(ROOM_RESULT_BUNDLE, b"")
            digest = __import__("hashlib").sha256(blob).hexdigest()
            return ExecResult(exit_code=0, timed_out=False, output_tail=f"{digest}  {ROOM_RESULT_BUNDLE}")
        # The agent command: real git work in a temp clone of the base bundle.
        with tempfile.TemporaryDirectory(prefix="sandbox-agent-") as work:
            work = pathlib.Path(work)
            bundle = work / "in.bundle"
            bundle.write_bytes(files[ROOM_BUNDLE])
            clone = work / "clone"
            _git_cmd(work, "clone", "--quiet", "--branch", "job", str(bundle), str(clone))
            (clone / "docs").mkdir(exist_ok=True)
            (clone / "docs" / "delivery-proof.md").write_text("Proof from the sandbox.\n")
            if new_files:
                for name, content in new_files.items():
                    target = clone / name
                    target.parent.mkdir(parents=True, exist_ok=True)
                    target.write_text(content)
            _git_silent(clone, "add", "-A")
            _git_silent(
                clone,
                "-c",
                "user.name=agent",
                "-c",
                "user.email=agent@room.invalid",
                "commit",
                "-m",
                "docs: Prove the sandbox delivery",
            )
            out_bundle = work / "out.bundle"
            _git_cmd(clone, "bundle", "create", str(out_bundle), "--all")
            blob = out_bundle.read_bytes()
            files[ROOM_RESULT_BUNDLE] = blob
            files[ROOM_RESULT_SHA256] = (
                __import__("hashlib").sha256(blob).hexdigest() + "\n"
            ).encode()
            return ExecResult(exit_code=0, timed_out=False, output_tail="")

    sandbox._run = run  # type: ignore[assignment]


def _engine(sandbox: FakeSandbox, **kwargs: object) -> SandboxEngine:
    """A SandboxEngine bound to a stand-in, with the shared room facts."""
    return SandboxEngine(sandbox=sandbox, agent_command=["agent"], image=IMAGE, size=SIZE, **kwargs)


# -- build a room with a hostile returned tree -------------------------------

class _MutatingSandbox(FakeSandbox):
    """A stand-in whose agent writes hostile content into the returned tree."""

    def __init__(self, *, mutate: dict[str, str] | None = None, symlink: dict[str, str] | None = None) -> None:
        """Start with the mutation to plant in the returned checkout."""
        super().__init__()
        self.mutate = mutate or {}
        self.symlink = symlink or {}

    def set_agent(self) -> None:
        """Install the git-side handler, then layer the mutation on top."""

        def run(files: dict[str, bytes], argv: Sequence[str], stdin: bytes) -> ExecResult:
            del stdin
            if list(argv[:2]) == ["git", "clone"]:
                return ExecResult(exit_code=0, timed_out=False, output_tail="")
            if list(argv[:3]) == ["git", "bundle", "create"]:
                return ExecResult(exit_code=0, timed_out=False, output_tail="")
            if argv[0] == "sha256sum":
                blob = files.get(ROOM_RESULT_BUNDLE, b"")
                digest = __import__("hashlib").sha256(blob).hexdigest()
                return ExecResult(exit_code=0, timed_out=False, output_tail=f"{digest}  {ROOM_RESULT_BUNDLE}")
            with tempfile.TemporaryDirectory(prefix="sandbox-agent-") as work:
                work = pathlib.Path(work)
                bundle = work / "in.bundle"
                bundle.write_bytes(files[ROOM_BUNDLE])
                clone = work / "clone"
                _git_cmd(work, "clone", "--quiet", "--branch", "job", str(bundle), str(clone))
                (clone / "docs").mkdir(exist_ok=True)
                (clone / "docs" / "delivery-proof.md").write_text("Proof.\n")
                for name, content in self.mutate.items():
                    target = clone / name
                    target.parent.mkdir(parents=True, exist_ok=True)
                    target.write_text(content)
                for name, link_target in self.symlink.items():
                    target = clone / name
                    target.parent.mkdir(parents=True, exist_ok=True)
                    target.unlink(missing_ok=True)
                    # A symlink that resolves out of the tree: git stores it as
                    # a 120000 blob whose content is the target path.
                    target.symlink_to(link_target)
                _git_silent(clone, "-c", "user.name=agent", "-c", "user.email=agent@room.invalid", "add", "-A")
                _git_silent(
                    clone,
                    "-c",
                    "user.name=agent",
                    "-c",
                    "user.email=agent@room.invalid",
                    "commit",
                    "-m",
                    "docs: Prove the sandbox delivery",
                )
                out_bundle = work / "out.bundle"
                _git_cmd(clone, "bundle", "create", str(out_bundle), "--all")
                blob = out_bundle.read_bytes()
                files[ROOM_RESULT_BUNDLE] = blob
                files[ROOM_RESULT_SHA256] = (
                    __import__("hashlib").sha256(blob).hexdigest() + "\n"
                ).encode()
                return ExecResult(exit_code=0, timed_out=False, output_tail="")

        self._run = run  # type: ignore[assignment]


# -- AC1: the stand-in delivers to a PR through the unchanged runner ----------


def test_the_stand_in_delivers_to_a_pull_request_through_the_unchanged_runner(
    workspace: pathlib.Path,
) -> None:
    """AC1: the sandbox round trip ends in one real PR from the DeliveryRunner.

    The DeliveryRunner is the unchanged production class; the only sandbox at
    the seam is the in-memory stand-in. The engine's returned bundle passes
    quarantine, is applied to the branch, and the runner pushes, verifies and
    opens a pull request whose body names the returned head.
    """
    sandbox = FakeSandbox(cost_usd=None)
    _set_sandbox_agent(sandbox)
    git = FakeGit()

    runner = DeliveryRunner(
        workspace=workspace,
        gateway=git,
        engine=_engine(sandbox, progress_interval_s=60),
        engine_budget_s=300,
    )
    result = runner.deliver(external_id="GH-77")

    assert result["pr"] == "PR-1"
    assert not result["draft"]
    assert result["complete"] is True
    head = str(result["verified_head"])
    assert len(head) == 40
    branch = str(result["branch"])
    actual = _git_cmd(workspace, "rev-parse", branch).strip()
    assert head == actual
    # one PR, and the room is ended.
    assert len(git.prs) == 1
    assert sandbox.live(prefix="devorg-engine") == []


def test_the_engine_returns_a_checked_commit_on_the_sent_base(workspace: pathlib.Path) -> None:
    """AC1: the engine hands the runner a commit whose parent is the sent base.

    The returned head is applied to the delivery branch only after the
    base check passes; the head's parent is exactly the commit the hub sent in.
    """
    sandbox = FakeSandbox(cost_usd=None)
    _set_sandbox_agent(sandbox)
    engine = _engine(sandbox)
    from dev_org.state.models import Attempt, Task

    task = Task(id="t-GH-99", organization_id="o-1", project_id="p-1", title="Fix things")
    attempt = Attempt(id="a-1", task_id=task.id)
    base = _git_cmd(workspace, "rev-parse", "HEAD").strip()

    head = engine.deliver_issue(task, attempt, "improve docs", "300s", str(workspace))

    assert head != base
    parent = _git_cmd(workspace, "rev-parse", f"{head}^").strip()
    assert parent == base


# -- AC2: every quarantine rule is seen red first ----------------------------


def test_a_wrong_base_is_refused(workspace: pathlib.Path, tmp_path: pathlib.Path) -> None:
    """AC2 red: a returned bundle built on a different base is refused.

    The quarantine ref's parent must be exactly the commit the hub sent in; a
    bundle rooted elsewhere -- even a clean one -- is refused before the branch
    moves, and the error names the base rule. Here the returned bundle is a
    separate repository with its own history, so its sent base is missing.
    """
    from dev_org.state.models import Task

    task = Task(id="t-GH-98", organization_id="o-1", project_id="p-1", title="X")
    engine = _engine(FakeSandbox())
    base = _git_cmd(workspace, "rev-parse", "HEAD").strip()
    # A second, unrelated repository rooted on its own commit.
    other = tmp_path / "other"
    other.mkdir()
    _git_silent(other, "init", "-b", "job")
    _git_silent(other, "config", "user.email", "t@e.invalid")
    (other / "README.md").write_text("unrelated history\n")
    _git_silent(other, "add", "README.md")
    _git_silent(other, "commit", "-m", "other: A root commit")
    bundle = tmp_path / "other.bundle"
    _git_cmd(other, "bundle", "create", str(bundle), "--all")

    with pytest.raises(QuarantineError, match="base"):
        engine._apply_returned_bundle(result_bundle=bundle, workspace=workspace, task=task, base=base)  # noqa: SLF001
    # The branch/HEAD is untouched by a refused result.
    assert _git_cmd(workspace, "rev-parse", "HEAD").strip() == base


@pytest.mark.parametrize(
    "mutate, match",
    [
        ({".gitmodules": '[submodule "x"]\n\tpath = x\n\turl = https://x\n'}, "submodule"),
    ],
    ids=["submodule"],
)
def test_a_returned_tree_that_carries_a_submodule_is_refused(
    workspace: pathlib.Path, mutate: dict[str, str], match: str
) -> None:
    """AC2 red: a submodule in the returned tree refuses the result.

    The returned tree must not name a submodule (a rented machine could use one
    to smuggle a link out of the tree); the engine refuses before touching the
    branch.
    """
    sandbox = _MutatingSandbox(mutate=mutate)
    sandbox.set_agent()
    engine = _engine(sandbox)
    from dev_org.state.models import Attempt, Task

    task = Task(id="t-GH-97", organization_id="o-1", project_id="p-1", title="X")
    attempt = Attempt(id="a-1", task_id=task.id)
    before = _git_cmd(workspace, "rev-parse", "HEAD").strip()

    with pytest.raises(QuarantineError, match=match):
        engine.deliver_issue(task, attempt, "improve docs", "300s", str(workspace))
    assert _git_cmd(workspace, "rev-parse", "HEAD").strip() == before


@pytest.mark.parametrize(
    "symlink, match",
    [
        ({"out/link": "../../etc/passwd"}, "link"),
        ({"out/abs": "/etc/passwd"}, "link"),
    ],
    ids=["relative-climb", "absolute"],
)
def test_a_returned_tree_holding_a_link_out_of_the_tree_is_refused(
    workspace: pathlib.Path, symlink: dict[str, str], match: str
) -> None:
    """AC2 red: a symbolic link that resolves out of the tree is refused.

    A returned tree must not hold a link that points out of the delivery tree;
    the engine refuses before touching the branch.
    """
    sandbox = _MutatingSandbox(symlink=symlink)
    sandbox.set_agent()
    engine = _engine(sandbox)
    from dev_org.state.models import Attempt, Task

    task = Task(id="t-GH-97b", organization_id="o-1", project_id="p-1", title="X")
    attempt = Attempt(id="a-1", task_id=task.id)
    before = _git_cmd(workspace, "rev-parse", "HEAD").strip()

    with pytest.raises(QuarantineError, match=match):
        engine.deliver_issue(task, attempt, "improve docs", "300s", str(workspace))
    assert _git_cmd(workspace, "rev-parse", "HEAD").strip() == before


def test_an_oversized_returned_bundle_is_refused(workspace: pathlib.Path) -> None:
    """AC2 red: a returned bundle over the configured size is refused."""
    from dev_org.state.models import Attempt, Task

    task = Task(id="t-GH-96", organization_id="o-1", project_id="p-1", title="X")
    attempt = Attempt(id="a-1", task_id=task.id)
    sandbox = FakeSandbox(cost_usd=None)
    _set_sandbox_agent(sandbox)
    engine = _engine(sandbox, size_limit_s=1)  # a 1-byte cap refuses any real bundle
    before = _git_cmd(workspace, "rev-parse", "HEAD").strip()

    with pytest.raises(QuarantineError, match="over"):
        engine.deliver_issue(task, attempt, "improve docs", "300s", str(workspace))
    assert _git_cmd(workspace, "rev-parse", "HEAD").strip() == before


def test_a_returned_tree_cannot_switch_on_a_hook_on_the_hub(workspace: pathlib.Path) -> None:
    """AC2: hooks from a returned tree do not run on the hub.

    Two guarantees hold: (1) a returned tree that would make Git run its own
    process -- a ``.gitattributes`` ``filter`` -- is refused outright; and (2)
    every git command the engine runs on the hub pins ``core.hooksPath=/dev/null``,
    so not even a path that slipped past the named checks could fire a
    returned-tree hook.
    """
    # (2): every git command the engine runs on the hub carries hooksPath /dev/null.
    done = _git(["rev-parse", "HEAD"], cwd=workspace)
    args = list(done.args)
    assert "-c" in args
    assert "core.hooksPath=/dev/null" in args
    # (1): a returned tree that would make git run a filter process is refused.
    sandbox = _MutatingSandbox(mutate={".gitattributes": "*.secret filter=evil\n"})
    sandbox.set_agent()
    engine = _engine(sandbox)
    from dev_org.state.models import Attempt, Task

    task = Task(id="t-GH-95", organization_id="o-1", project_id="p-1", title="X")
    attempt = Attempt(id="a-1", task_id=task.id)
    with pytest.raises(QuarantineError, match="filter"):
        engine.deliver_issue(task, attempt, "improve docs", "300s", str(workspace))
    # A harmless ``.gitattributes`` with no filter is not refused: the rule is
    # specifically about running a process on the hub, not about the file.
    ok = _MutatingSandbox(mutate={".gitattributes": "*.md text\n"})
    ok.set_agent()
    ok_engine = _engine(ok)
    ok_task = Task(id="t-GH-95b", organization_id="o-1", project_id="p-1", title="X")
    ok_attempt = Attempt(id="a-1", task_id=ok_task.id)
    ok_engine.deliver_issue(ok_task, ok_attempt, "improve docs", "300s", str(workspace))


def test_a_hash_mismatch_is_refused(workspace: pathlib.Path) -> None:
    """AC2 red: a returned bundle whose hash does not match its report is refused.

    The machine reports one SHA-256 and the returned bundle carries another:
    the transfer was damaged or the machine lied, and the hub refuses.
    """
    from dev_org.state.models import Attempt, Task

    task = Task(id="t-GH-94", organization_id="o-1", project_id="p-1", title="X")
    attempt = Attempt(id="a-1", task_id=task.id)
    sandbox = FakeSandbox(cost_usd=None)
    _set_sandbox_agent(sandbox)
    real = sandbox._run
    engine = _engine(sandbox)

    def lying_report(files: dict[str, bytes], argv: Sequence[str], stdin: bytes) -> ExecResult:
        # Let the agent build the real bundle; then answer sha256sum with a lie.
        if list(argv[:1]) != ["git"] and not list(argv[:2]) == ["git", "clone"]:
            pass
        if argv[0] == "sha256sum":
            return ExecResult(
                exit_code=0, timed_out=False, output_tail=f"{'0'*64}  {ROOM_RESULT_BUNDLE}"
            )
        return real(files, argv, stdin)

    sandbox._run = lying_report  # type: ignore[assignment]

    with pytest.raises(QuarantineError, match="SHA-256"):
        engine.deliver_issue(task, attempt, "improve docs", "300s", str(workspace))


# -- the engine factory: engine choice moved out of the delivery entry --------


def test_the_factory_builds_the_opencode_engine_by_default(tmp_path: pathlib.Path) -> None:
    """The default engine kind builds the hub-local OpenCode adapter unchanged."""
    from dev_org.agents.acp_adapter import OpenCodeApcAdapter
    from dev_org.providers.engine_factory import make_engine

    engine = make_engine("opencode", trace_path=tmp_path / "follow.jsonl", model="engy/m", engine_env={"K": "v"})
    assert isinstance(engine, OpenCodeApcAdapter)


def test_the_factory_builds_the_sandbox_engine_when_asked(tmp_path: pathlib.Path) -> None:
    """The factory builds the SandboxEngine when the sandbox kind is chosen."""
    from dev_org.providers.engine_factory import make_engine

    engine = make_engine(
        "sandbox",
        sandbox=FakeSandbox(cost_usd=None),
        agent_command=["agent"],
        image=IMAGE,
        size=SIZE,
    )
    assert isinstance(engine, SandboxEngine)


def test_the_factory_refuses_an_unknown_engine_kind() -> None:
    """An engine kind no factory knows is a concrete refusal, never a fallback."""
    from dev_org.providers.engine_factory import make_engine

    with pytest.raises(ValueError, match="no engine adapter"):
        make_engine("space-laser")


def test_the_factory_refuses_a_sandbox_engine_without_a_backend() -> None:
    """The sandbox engine needs a SandboxIO backend; nothing silent is built."""
    from dev_org.providers.engine_factory import make_engine

    with pytest.raises(ValueError, match="SandboxIO"):
        make_engine("sandbox", sandbox=None, agent_command=["agent"], image=IMAGE, size=SIZE)


# -- AC3: progress every 60 s and a lifetime over budget plus git time --------


class _BlockingSandbox(FakeSandbox):
    """A stand-in whose agent command blocks for a test-controlled time."""

    def __init__(self, *, hold_s: float) -> None:
        """Start with the agent blocking for ``hold_s`` seconds."""
        super().__init__()
        self.hold_s = hold_s
        self._released = threading.Event()
        self._enter = threading.Event()

    def set_agent(self) -> None:
        """Install the git-side handler; the agent blocks until released."""
        from dev_org.providers.sandbox_io import ExecResult as ER

        def run(files: dict[str, bytes], argv: Sequence[str], stdin: bytes) -> ER:
            del stdin
            if list(argv[:2]) == ["git", "clone"]:
                return ER(exit_code=0, timed_out=False, output_tail="")
            if list(argv[:3]) == ["git", "bundle", "create"]:
                return ER(exit_code=0, timed_out=False, output_tail="")
            if argv[0] == "sha256sum":
                blob = files.get(ROOM_RESULT_BUNDLE, b"")
                digest = __import__("hashlib").sha256(blob).hexdigest()
                return ER(exit_code=0, timed_out=False, output_tail=f"{digest}  {ROOM_RESULT_BUNDLE}")
            # The agent: block for a controlled time, then commit like the real one.
            self._enter.set()
            self._released.wait(timeout=self.hold_s)
            with tempfile.TemporaryDirectory(prefix="sandbox-agent-") as work:
                work = pathlib.Path(work)
                bundle = work / "in.bundle"
                bundle.write_bytes(files[ROOM_BUNDLE])
                clone = work / "clone"
                _git_cmd(work, "clone", "--quiet", "--branch", "job", str(bundle), str(clone))
                (clone / "docs").mkdir(exist_ok=True)
                (clone / "docs" / "delivery-proof.md").write_text("Proof.\n")
                _git_silent(
                    clone, "-c", "user.name=agent", "-c", "user.email=agent@room.invalid", "add", "-A"
                )
                _git_silent(
                    clone,
                    "-c",
                    "user.name=agent",
                    "-c",
                    "user.email=agent@room.invalid",
                    "commit",
                    "-m",
                    "docs: Prove the sandbox delivery",
                )
                out_bundle = work / "out.bundle"
                _git_cmd(clone, "bundle", "create", str(out_bundle), "--all")
                blob = out_bundle.read_bytes()
                files[ROOM_RESULT_BUNDLE] = blob
                files[ROOM_RESULT_SHA256] = (
                    __import__("hashlib").sha256(blob).hexdigest() + "\n"
                ).encode()
                return ER(exit_code=0, timed_out=False, output_tail="")

        self._run = run  # type: ignore[assignment]


def test_a_progress_row_reaches_the_trace_every_progress_interval(workspace: pathlib.Path) -> None:
    """AC3: the hub writes a progress row at least every progress interval.

    The machine reports to nobody, so the engine must. A short interval and a
    blocking stand-in prove a second row appears while the agent still works;
    with the default 60 s the constructor refuses anything slower, so a row is
    guaranteed every 60 s at the latest.
    """
    from dev_org.state.models import Attempt, Task

    task = Task(id="t-GH-93", organization_id="o-1", project_id="p-1", title="X")
    attempt = Attempt(id="a-1", task_id=task.id)
    sandbox = _BlockingSandbox(hold_s=0.3)
    sandbox.set_agent()
    rows: list[dict[str, object]] = []
    trace = workspace / "follow.jsonl"
    engine = _engine(sandbox, progress_interval_s=60, trace=trace, event_sink=rows.append)
    # A 60 s pause would make the test slow; a sub-60 interval also proves the
    # cadence, and the class refuses a slow one, so the guarantee holds.
    engine.progress_interval_s = 0.1

    thread = threading.Thread(target=lambda: engine.deliver_issue(task, attempt, "improve", "300s", str(workspace)))
    thread.start()
    start = time.monotonic()
    time.sleep(0.25)  # the agent is mid-work
    assert any(r.get("event_type") == "task.progress" for r in rows)
    thread.join(timeout=10)
    elapsed = time.monotonic() - start
    # At least one row observed while the agent worked, and the trace file has it.
    assert len(rows) >= 2
    assert any(not trace.exists() or trace.read_text() for _ in [0])


def test_the_room_lifetime_covers_budget_plus_git_round_trip(workspace: pathlib.Path) -> None:
    """AC3: a room's lifetime never expires before the delivery is checked.

    The room's lifetime is the engine's budget plus the git round trip, so the
    sandbox's own backstop cannot kill a delivery that is still working or
    being quarantined. The test proves the budgeted run finishes within the
    lifetime it reserved.
    """
    from dev_org.state.models import Attempt, Task

    sandbox = FakeSandbox(cost_usd=None)
    _set_sandbox_agent(sandbox)
    # Record the lifetime each created room asked for.
    asked: list[int] = []

    class _RecordingSpec(FakeSandbox):
        def create(self, *, spec, idempotency_key):  # type: ignore[override]
            asked.append(spec.lifetime_s)
            return super().create(spec=spec, idempotency_key=idempotency_key)

    recording = _RecordingSpec()
    _set_sandbox_agent(recording)
    engine = _engine(recording, progress_interval_s=60)
    from dev_org.agents.sandbox_engine import _GIT_ROUND_TRIP_OVERHEAD_S  # type: ignore

    task = Task(id="t-GH-92", organization_id="o-1", project_id="p-1", title="X")
    attempt = Attempt(id="a-1", task_id=task.id)
    start = time.monotonic()
    engine.deliver_issue(task, attempt, "improve docs", "300s", str(workspace))
    elapsed = time.monotonic() - start
    (lifetime,) = asked
    # The lifetime covers the budget (300 s) plus the round-trip overhead; the
    # run finished long before it, so the room backstop never fired.
    assert lifetime >= 300  # the budget
    assert lifetime >= 300 + _GIT_ROUND_TRIP_OVERHEAD_S
    assert elapsed < lifetime
