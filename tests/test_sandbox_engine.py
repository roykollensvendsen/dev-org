"""An engine delivers an issue from inside a sandbox (issue #347).

The sandbox is the in-memory ``FakeSandbox``; its engine command unpacks the
bundle it was sent, lets the test change the tree, and packs a bundle back.
"""

from __future__ import annotations

import json
import pathlib
import re
import shutil
import subprocess
import sys
import tempfile
import time
from decimal import Decimal
from typing import TYPE_CHECKING

import pytest
from tests.rented_room import RentedRoom

from dev_org.adapters.agents import sandbox_quarantine
from dev_org.adapters.agents.sandbox import room as sandbox_room
from dev_org.adapters.agents.sandbox.engine import (
    ERROR_TAIL,
    IN_BUNDLE,
    MAX_PROGRESS_GAP_S,
    OUT_BUNDLE,
    PROGRESS_EVERY_S,
    RoomFiles,
    SandboxEngine,
    SandboxTimes,
)
from dev_org.adapters.agents.sandbox_quarantine import QuarantineRefusedError
from dev_org.adapters.agents.test_scope import AFFECTED_TESTS_RULE
from dev_org.adapters.gateway.service import GatewayService, OperationJournal
from dev_org.adapters.machines.providers.sandbox_io import ExecResult, FakeSandbox, SandboxSpec
from dev_org.core.delivery.steps.delivery import DeliveryError, DeliveryRunner, make_policy
from dev_org.core.delivery.steps.delivery.engine_report import parse_engine_report
from dev_org.foundation.state.models import Attempt, Task
from dev_org.model.contracts.adapter_contracts.engine import DeliveryPartialError, EngineError

if TYPE_CHECKING:
    from collections.abc import Callable, Sequence

SPEC = SandboxSpec(image="img", size="small", network="deny_all", lifetime_s=600, cap_usd=Decimal(1))
TIMES = SandboxTimes(lease_s=900, engine_s=600, checks_s=120, git_s=60)


def _git(where: pathlib.Path, *args: str) -> str:
    done = subprocess.run(["git", *args], cwd=where, capture_output=True, text=True, check=False)
    assert done.returncode == 0, done.stderr
    return done.stdout.strip()


def _commit(where: pathlib.Path, subject: str) -> None:
    _git(where, "add", "-A")
    _git(
        where,
        "-c",
        "user.email=e@x",
        "-c",
        "user.name=engine",
        "commit",
        "--quiet",
        "--allow-empty",
        "-m",
        subject,
    )


@pytest.fixture
def workspace(tmp_path: pathlib.Path) -> pathlib.Path:
    """A hub working copy with one commit on main."""
    hub = tmp_path / "hub"
    hub.mkdir()
    _git(hub, "init", "--quiet", "-b", "main")
    _git(hub, "config", "user.email", "test@dev-org.local")
    _git(hub, "config", "user.name", "dev-org test")
    (hub / "docs").mkdir()
    (hub / "docs" / "README.md").write_text("Docs root.\n")
    _commit(hub, "init")
    return hub


def _engine_in_room(
    change: Callable[[pathlib.Path], None], *, from_scratch: bool = False
) -> Callable[[dict[str, bytes], Sequence[str], bytes], ExecResult]:
    """A sandbox command: clone the sent bundle, apply ``change``, commit, bundle back."""

    def run(files: dict[str, bytes], argv: Sequence[str], stdin: bytes) -> ExecResult:
        del argv, stdin
        with tempfile.TemporaryDirectory() as scratch:
            root = pathlib.Path(scratch)
            (root / IN_BUNDLE).write_bytes(files[IN_BUNDLE])
            tree = root / "tree"
            if from_scratch:
                tree.mkdir()
                _git(tree, "init", "--quiet", "-b", "main")
            else:
                _git(root, "clone", "--quiet", str(root / IN_BUNDLE), str(tree))
            change(tree)
            _commit(tree, "docs: Record the work the sandbox made")
            _git(tree, "bundle", "create", "--quiet", str(root / OUT_BUNDLE), "HEAD")
            files[OUT_BUNDLE] = (root / OUT_BUNDLE).read_bytes()
        return ExecResult(exit_code=0, timed_out=False, output_tail="done")

    return run


def _write_note(tree: pathlib.Path) -> None:
    (tree / "docs").mkdir(exist_ok=True)
    (tree / "docs" / "sandbox.md").write_text("Made in the sandbox.\n")


def _engine(
    sandbox: FakeSandbox, rows: list[dict[str, object]] | None = None, times: SandboxTimes = TIMES
) -> SandboxEngine:
    return SandboxEngine(
        sandbox=sandbox,
        spec=SPEC,
        command=["engine", "deliver"],
        times=times,
        trace=(rows if rows is not None else []).append,
    )


def _deliver(engine: SandboxEngine, workspace: pathlib.Path) -> str:
    task = Task(id="t-GH-347", organization_id="o", project_id="p", title="Sandbox")
    return engine.deliver_issue(task, Attempt(id="a-t-GH-347-1", task_id="t-GH-347"), "", "", str(workspace))


class _Git:
    """A publish double: one pull request per branch."""

    def __init__(self) -> None:
        self.prs: dict[str, str] = {}

    def publish_branch(self, *, base: str, branch: str, commit_message: str) -> str:
        del base, commit_message
        return branch

    def open_pr(self, *, branch: str, title: str, body: str, draft: bool, labels: tuple[str, ...]) -> str:
        del title, body, draft, labels
        return self.prs.setdefault(branch, f"PR-{len(self.prs) + 1}")

    def find_pr(self, *, branch: str) -> str | None:
        return self.prs.get(branch)


class _PartialGit(_Git):
    """A publish double that also keeps a partial delivery's work, as GitHub does."""

    def __init__(self) -> None:
        super().__init__()
        self.kept: list[tuple[str, str, str]] = []
        self.drafts: list[tuple[bool, tuple[str, ...]]] = []

    def open_pr(self, *, branch: str, title: str, body: str, draft: bool, labels: tuple[str, ...]) -> str:
        self.drafts.append((draft, tuple(labels)))
        return super().open_pr(branch=branch, title=title, body=body, draft=draft, labels=labels)

    def release_partial_pr(self, *, pr: str, branch: str, head_sha: str, issue: str) -> str:
        del pr
        self.kept.append((branch, head_sha, issue))
        return f"partial/{issue}/now"


class _Board:
    def read_issue(self, external_id: str) -> dict[str, object]:
        return {"external_id": external_id, "title": "Sandbox delivery", "body": "Run in a sandbox."}

    def update_issue(self, external_id: str, fields: dict[str, object]) -> None:
        del external_id, fields


# -- criterion 1 ----------------------------------------------------------------


def test_the_unchanged_runner_delivers_an_issue_to_a_pull_request_from_a_sandbox(
    workspace: pathlib.Path,
) -> None:
    sandbox = FakeSandbox(run=_engine_in_room(_write_note))
    git, journal = _Git(), OperationJournal()
    gateway = GatewayService(board=_Board(), git=git, policy=make_policy(), journal=journal)
    runner = DeliveryRunner(workspace=workspace, gateway=gateway, engine=_engine(sandbox), engine_budget_s=30)
    result = runner.deliver(external_id="GH-347")
    assert result is not None
    branch = str(result["branch"])
    assert git.prs == {branch: "PR-1"}
    assert _git(workspace, "show", f"{branch}:docs/sandbox.md") == "Made in the sandbox."
    assert sandbox.live(prefix="devorg-") == []


# -- criterion 2: every quarantine rule ---------------------------------------------


def _link_out(tree: pathlib.Path) -> None:
    (tree / "docs" / "escape").symlink_to("../../etc/passwd")


def _submodule(tree: pathlib.Path) -> None:
    _git(tree, "update-index", "--add", "--cacheinfo", f"160000,{'a' * 40},vendor/lib")
    (tree / "vendor" / "lib").mkdir(parents=True)  # an unfilled submodule keeps its index entry


def _refused(workspace: pathlib.Path, sandbox: FakeSandbox, words: str) -> None:
    before = _git(workspace, "rev-parse", "HEAD")
    with pytest.raises(QuarantineRefusedError, match=words):
        _deliver(_engine(sandbox), workspace)
    assert _git(workspace, "rev-parse", "HEAD") == before
    assert _git(workspace, "for-each-ref", "refs/quarantine/") == ""


def test_a_returned_commit_on_a_wrong_base_is_refused(workspace: pathlib.Path) -> None:
    _refused(workspace, FakeSandbox(run=_engine_in_room(_write_note, from_scratch=True)), "base")


def test_a_returned_submodule_is_refused(workspace: pathlib.Path) -> None:
    _refused(workspace, FakeSandbox(run=_engine_in_room(_submodule)), "submodule")


def test_a_returned_link_out_of_the_tree_is_refused(workspace: pathlib.Path) -> None:
    _refused(workspace, FakeSandbox(run=_engine_in_room(_link_out)), "link out of the tree")


def test_an_oversized_returned_bundle_is_refused(
    workspace: pathlib.Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr(sandbox_quarantine, "MAX_BUNDLE_BYTES", 10)
    _refused(workspace, FakeSandbox(run=_engine_in_room(_write_note)), "over the")


def test_a_link_inside_the_tree_is_taken(workspace: pathlib.Path) -> None:
    def link_in(tree: pathlib.Path) -> None:
        (tree / "docs" / "again").symlink_to("README.md")

    commit = _deliver(_engine(FakeSandbox(run=_engine_in_room(link_in))), workspace)
    assert _git(workspace, "rev-parse", "HEAD") == commit


def test_a_hook_in_a_returned_tree_does_not_run_on_the_hub(workspace: pathlib.Path) -> None:
    marker = workspace.parent / "hook-ran"
    _git(workspace, "config", "core.hooksPath", ".githooks")

    def plant_hook(tree: pathlib.Path) -> None:
        hooks = tree / ".githooks"
        hooks.mkdir()
        for name in ("post-merge", "post-checkout", "reference-transaction", "post-rewrite"):
            (hooks / name).write_text(f"#!/bin/sh\ntouch {marker}\n")
            (hooks / name).chmod(0o755)

    _deliver(_engine(FakeSandbox(run=_engine_in_room(plant_hook))), workspace)
    assert (workspace / ".githooks" / "post-merge").exists()
    assert not marker.exists()


def test_an_engine_that_fails_in_the_sandbox_is_a_blockage(workspace: pathlib.Path) -> None:
    def failing(files: dict[str, bytes], argv: Sequence[str], stdin: bytes) -> ExecResult:
        del files, argv, stdin
        return ExecResult(exit_code=2, timed_out=False, output_tail="boom")

    sandbox = FakeSandbox(run=failing)
    with pytest.raises(EngineError, match="boom"):
        _deliver(_engine(sandbox), workspace)
    assert sandbox.live(prefix="devorg-") == []


def test_a_failed_commands_last_lines_are_kept_up_to_the_limit(workspace: pathlib.Path) -> None:
    """A setup's named reason stands above the lines it quotes, so both must fit."""
    kept = "the reason" + "." * (ERROR_TAIL - len("the reason"))

    def failing(files: dict[str, bytes], argv: Sequence[str], stdin: bytes) -> ExecResult:
        del files, argv, stdin
        return ExecResult(exit_code=1, timed_out=False, output_tail=f"dropped{kept}")

    with pytest.raises(EngineError) as failed:
        _deliver(_engine(FakeSandbox(run=failing)), workspace)
    assert str(failed.value) == f"the engine in the sandbox ended with 1: {kept}"


class _StuckSandbox(FakeSandbox):
    """A sandbox whose rooms cannot be ended."""

    def end(self, resource_id: str) -> Decimal | None:
        msg = f"rm {resource_id} refused: needs --yes"
        raise RuntimeError(msg)


def test_the_record_keeps_the_deliverys_own_failure_ahead_of_the_removals(workspace: pathlib.Path) -> None:
    """Issue #2854: a refused removal replaced the reason the delivery stopped."""

    def failing(files: dict[str, bytes], argv: Sequence[str], stdin: bytes) -> ExecResult:
        del files, argv, stdin
        return ExecResult(exit_code=2, timed_out=False, output_tail="boom")

    events: list[dict[str, object]] = []
    gateway = GatewayService(board=_Board(), git=_Git(), policy=make_policy(), journal=OperationJournal())
    engine = _engine(_StuckSandbox(run=failing))
    runner = DeliveryRunner(
        workspace=workspace, gateway=gateway, engine=engine, engine_budget_s=30, event_sink=events.append
    )
    in_order = r"boom; then removing the machine fake-1 failed too: rm fake-1 refused: needs --yes"
    with pytest.raises(DeliveryError, match=in_order):
        runner.deliver(external_id="GH-347")
    [recorded] = [event for event in events if event["event_type"] == "session.engine_error"]
    assert re.search(in_order, str(recorded["payload"]))


def test_a_stop_stays_a_stop_when_the_room_cannot_be_ended(workspace: pathlib.Path) -> None:
    def stopped(files: dict[str, bytes], argv: Sequence[str], stdin: bytes) -> ExecResult:
        del files, argv, stdin
        raise SystemExit(143)

    with pytest.raises(SystemExit) as ended:
        _deliver(_engine(_StuckSandbox(run=stopped)), workspace)
    assert "removing the machine fake-1 failed too" in ended.value.__notes__[0]


# -- an engine that is stopped keeps its work (issue #2942) ------------------------

#: An engine that commits one file, changes another, writes its report, and does not finish.
UNFINISHED = """[ "$1" = --version ] && exit 0
echo one >committed.txt && git add committed.txt && git commit --quiet -m "docs: Record the first half"
echo two >changed.txt
echo more >>docs/README.md
mkdir -p .devorg && echo '{"intent": ["half"]}' >.devorg/report.json
: >.git/index.lock
"""


def _rented(room: RentedRoom, rows: list[dict[str, object]]) -> tuple[SandboxEngine, FakeSandbox]:
    """The engine whose room runs the real setup script."""
    sandbox = FakeSandbox(run=room.run)
    engine = _engine(sandbox, rows)
    engine.command = ("bash", sandbox_room.ROOM_FILE, "engy/model", "engy", "https://model.example", "1")
    engine.files = RoomFiles(
        written={sandbox_room.KEY_FILE: "key", sandbox_room.ROOM_FILE: sandbox_room.ROOM_SCRIPT},
        report=sandbox_room.REPORT_FILE,
    )
    return engine, sandbox


@pytest.fixture
def room(tmp_path: pathlib.Path) -> RentedRoom:
    return RentedRoom(tmp_path / "room")


@pytest.mark.parametrize(
    ("code", "why"), [(124, "the engine ran out of time (exit 124)"), (3, "the engine failed (exit 3)")]
)
def test_the_setup_script_packs_a_stopped_engines_work_and_the_record_says_why(
    workspace: pathlib.Path, room: RentedRoom, code: int, why: str
) -> None:
    room.installer("install", ".opencode/bin/opencode", f"{UNFINISHED}exit {code}")
    rows: list[dict[str, object]] = []
    engine, sandbox = _rented(room, rows)
    with pytest.raises(DeliveryPartialError) as cut_short:
        _deliver(engine, workspace)
    assert room.exit_codes == [code]
    assert (room.folder / "out.bundle").exists()
    assert cut_short.value.reason == f"t-GH-347: {why}"
    assert [row["reason"] for row in rows if row["kind"] == "sandbox.engine_stopped"] == [why]
    assert _git(workspace, "rev-parse", "HEAD") == cut_short.value.commit
    assert _git(workspace, "show", "HEAD~1:committed.txt") == "one"
    assert _git(workspace, "show", "HEAD:changed.txt") == "two"
    assert _git(workspace, "show", "HEAD:docs/README.md") == "Docs root.\nmore"
    assert ".devorg" not in _git(workspace, "ls-tree", "-r", "--name-only", "HEAD")
    said = _git(workspace, "log", "-1", "--format=%B")
    assert said.startswith("chore: Keep unfinished work on main\n\nAttempt a-t-GH-347-1\non issue #347 ended")
    assert said.endswith("- changed.txt\n- docs/README.md")
    assert "half" in (workspace / ".devorg" / "report.json").read_text()
    assert sandbox.live(prefix="devorg-") == []


def test_a_change_never_committed_is_in_the_bundle_of_an_engine_out_of_time(
    workspace: pathlib.Path, room: RentedRoom
) -> None:
    """Issue #2994: the engine commits nothing at all, and its time runs out."""
    room.installer(
        "install",
        ".opencode/bin/opencode",
        '[ "$1" = --version ] && exit 0\necho kept >>docs/README.md\nexit 124',
    )
    engine, _ = _rented(room, [])
    with pytest.raises(DeliveryPartialError):
        _deliver(engine, workspace)
    assert room.exit_codes == [124]
    returned = room.folder / "returned"
    _git(room.folder, "clone", "--quiet", str(room.folder / "out.bundle"), str(returned))
    assert (returned / "docs" / "README.md").read_text() == "Docs root.\nkept\n"


def test_changes_staged_or_not_come_back_in_one_commit_that_names_the_attempt(
    workspace: pathlib.Path, room: RentedRoom
) -> None:
    """Issue #2994: an engine that ends well may forget to commit too."""
    before = _git(workspace, "rev-parse", "HEAD")
    room.installer(
        "install",
        ".opencode/bin/opencode",
        '[ "$1" = --version ] && exit 0\necho a >staged.txt && git add staged.txt\necho b >loose.txt',
    )
    engine, _ = _rented(room, [])
    commit = _deliver(engine, workspace)
    assert room.exit_codes == [0]
    assert _git(workspace, "rev-parse", f"{commit}~1") == before
    assert _git(workspace, "show", "--name-only", "--format=", commit) == "loose.txt\nstaged.txt"
    assert "Attempt a-t-GH-347-1\n" in _git(workspace, "log", "-1", "--format=%B", commit)


def test_the_brief_keeps_the_engine_in_its_folder_and_the_report_names_any_other_copy(
    workspace: pathlib.Path, room: RentedRoom
) -> None:
    """Issue #2994: an engine did its work in a second working copy, and nobody was told."""
    elsewhere, inside, unrelated = room.shared / "copy", room.home / "work" / "copy", room.shared / "other"
    room.installer(
        "install",
        ".opencode/bin/opencode",
        f"""[ "$1" = --version ] && exit 0
echo kept >kept.txt
git worktree add --quiet -b side {elsewhere}
git clone --quiet . {inside}
git init --quiet {unrelated}
mkdir -p .devorg && echo '{{"intent": ["why"], "weak_points": "mine"}}' >.devorg/report.json
""",
    )
    engine, _ = _rented(room, [])
    commit = _deliver(engine, workspace)
    brief = (room.home / "mandate.md").read_text()
    assert "Do all work in the folder you were started in" in brief
    assert "Never make or use another one" in brief
    assert _git(workspace, "show", "--name-only", "--format=", commit) == "kept.txt"
    report = json.loads((workspace / ".devorg" / "report.json").read_text())
    assert report["intent"] == ["why"]
    mine, *named = report["weak_points"]
    assert mine == "mine"
    assert sorted(re.findall(r"repository at (\S+);", " ".join(named))) == sorted(
        [str(elsewhere), str(inside)]
    )


def test_another_working_copy_is_told_when_the_engine_wrote_no_report(
    workspace: pathlib.Path, room: RentedRoom
) -> None:
    elsewhere = room.shared / "copy"
    room.installer(
        "install",
        ".opencode/bin/opencode",
        f'[ "$1" = --version ] && exit 0\ngit worktree add --quiet -b side {elsewhere}\nexit 124',
    )
    engine, _ = _rented(room, [])
    with pytest.raises(EngineError, match=f"other working copies .*: {elsewhere}"):
        _deliver(engine, workspace)
    report = parse_engine_report(json.loads((room.folder / "report.json").read_text()))
    assert report is not None
    assert str(elsewhere) in report.weak_points[0]


#: Gives the inner repository its first commit.
STARTED = "git -C side commit --quiet --allow-empty -m start"


@pytest.mark.parametrize("first", ["", STARTED, f"{STARTED} && git add side"])
def test_a_repository_made_inside_the_folder_does_not_cost_the_other_changes(
    workspace: pathlib.Path, room: RentedRoom, first: str
) -> None:
    """Issue #2994: git refuses to stage an empty one, and the hub refuses one that has a commit."""
    room.installer(
        "install",
        ".opencode/bin/opencode",
        f"""[ "$1" = --version ] && exit 0
git config --global user.name e && git config --global user.email e@x
echo kept >kept.txt
git init --quiet side && echo inner >side/inner.txt
{first}
exit 124""",
    )
    engine, _ = _rented(room, [])
    with pytest.raises(DeliveryPartialError) as stopped:
        _deliver(engine, workspace)
    commit = stopped.value.commit
    assert _git(workspace, "show", "--name-only", "--format=", commit) == "kept.txt"
    report = json.loads((workspace / ".devorg" / "report.json").read_text())
    assert str(room.home / "work" / "side") in report["weak_points"][0]


def test_an_engine_stopped_by_the_real_clock_keeps_its_work(
    workspace: pathlib.Path, room: RentedRoom
) -> None:
    clock, sleep = shutil.which("timeout"), shutil.which("sleep")
    room.play("timeout", f'case "$*" in */dev/tcp/*) exit 0 ;; esac; exec {clock} "$@"')
    room.installer("install", ".opencode/bin/opencode", f"{UNFINISHED}exec {sleep} 30")
    engine, _ = _rented(room, [])
    with pytest.raises(DeliveryPartialError, match="ran out of time"):
        _deliver(engine, workspace)
    assert room.exit_codes == [124]
    assert _git(workspace, "show", "HEAD:changed.txt") == "two"


def test_a_stopped_engine_that_changed_nothing_is_a_blockage(
    workspace: pathlib.Path, room: RentedRoom
) -> None:
    before = _git(workspace, "rev-parse", "HEAD")
    room.installer("install", ".opencode/bin/opencode", '[ "$1" = --version ] && exit 0\nexit 124')
    engine, _ = _rented(room, [])
    with pytest.raises(EngineError, match=r"(?s)ended with 124.*no work was kept: .* adds no commit"):
        _deliver(engine, workspace)
    assert _git(workspace, "rev-parse", "HEAD") == before


def test_a_rented_delivery_out_of_time_is_kept_as_a_partial_branch(
    workspace: pathlib.Path, room: RentedRoom
) -> None:
    room.installer("install", ".opencode/bin/opencode", f"{UNFINISHED}exit 124")
    engine, _ = _rented(room, [])
    git = _PartialGit()
    gateway = GatewayService(board=_Board(), git=git, policy=make_policy(), journal=OperationJournal())
    events: list[dict[str, object]] = []
    runner = DeliveryRunner(
        workspace=workspace, gateway=gateway, engine=engine, engine_budget_s=30, event_sink=events.append
    )
    result = runner.deliver(external_id="GH-347")
    assert result is not None
    assert (result["partial"], result["draft"], result["outcome"]) == (True, True, "partial")
    [(branch, head, issue)] = git.kept
    assert (branch, issue) == (result["branch"], "GH-347")
    assert _git(workspace, "show", f"{head}:changed.txt") == "two"
    assert git.drafts == [(True, ("partial", "needs:split"))]
    assert "delivery.partial_released" in {event["event_type"] for event in events}


# -- the engine's own test runs on the machine (issue #2995) -----------------------

#: An engine that makes two test files, one of which starts pytest itself, and runs one command.
RUNS_TESTS = """[ "$1" = --version ] && exit 0
mkdir -p tests
echo 'def test_one(): pass' >tests/test_one.py
cat >tests/test_nested.py <<'END'
import subprocess, sys
def test_nested(tmp_path):
    (tmp_path / "test_inner.py").write_text("def test_inner(): pass")
    subprocess.run([sys.executable, "-m", "pytest"], cwd=tmp_path, check=True)
END
code=0
{command} >said.txt 2>&1 || code=$?
echo "$code" >code.txt
git add said.txt code.txt && git commit --quiet -m "docs: Record what the test run said"
"""


def _said_in_room(workspace: pathlib.Path, room: RentedRoom, command: str) -> tuple[str, str]:
    """The exit code and words of a command the engine runs inside the real setup script."""
    tools = pathlib.Path(sys.executable).parent
    room.play("python3", f'exec {sys.executable} "$@"')
    room.installer("install", ".opencode/bin/opencode", RUNS_TESTS.replace("{command}", command))
    room.installer("install.sh", ".local/bin/uv", f'[ "$1" = run ] || exit 0; shift; exec {tools}/"$@"')
    engine, _ = _rented(room, [])
    _deliver(engine, workspace)
    return _git(workspace, "show", "HEAD:code.txt"), _git(workspace, "show", "HEAD:said.txt")


@pytest.mark.parametrize(
    "command",
    [
        "uv run pytest -q",
        "uv run python -m pytest",
        "python3 -W error -m pytest -k one",
        "uv run pytest tests/",
        'uv run pytest "$PWD/tests" tests/test_one.py',
        "uv run pytest --ignore tests/test_nested.py",
        "uv run dev-org check",
        "uv run python -m dev_org check",
    ],
)
def test_the_setup_script_refuses_the_engine_a_whole_suite_run(
    workspace: pathlib.Path, room: RentedRoom, command: str
) -> None:
    assert _said_in_room(workspace, room, command) == ("2", f"refused: {AFFECTED_TESTS_RULE}")
    assert "dev-org runs them after you stop" in AFFECTED_TESTS_RULE


@pytest.mark.parametrize(
    ("command", "words"),
    [
        ("uv run pytest tests/test_one.py", "1 passed"),
        ("uv run python -m pytest -q tests/test_one.py::test_one tests/test_nested.py", "2 passed"),
        ("uv run pytest --version", "pytest"),
        ("python3 -c 'print(1)' pytest", "1"),
    ],
)
def test_the_setup_script_lets_the_engine_run_the_test_files_it_names(
    workspace: pathlib.Path, room: RentedRoom, command: str, words: str
) -> None:
    code, said = _said_in_room(workspace, room, command)
    assert (code, words in said) == ("0", True), said


def test_one_delivery_is_refused_the_whole_suite_and_runs_a_named_file(
    workspace: pathlib.Path, room: RentedRoom
) -> None:
    both = "{ uv run pytest; echo then $?; uv run pytest tests/test_one.py; }"
    code, said = _said_in_room(workspace, room, both)
    assert said.startswith(f"refused: {AFFECTED_TESTS_RULE}\nthen 2\n")
    assert (code, "1 passed" in said) == ("0", True)


def test_the_verification_guide_leaves_its_full_checks_to_dev_org() -> None:
    """The engine that ran the whole suite again and again quoted this guide's list of checks."""
    root = pathlib.Path(__file__).parents[1]
    guide = (root / "skills" / "dev-org-delivery-verification" / "SKILL.md").read_text(encoding="utf-8")
    before_the_list = guide.split("## The gate that catches what lint misses")[1].split("\n1. ")[0]
    said = " ".join(before_the_list.split())
    assert "dev-org runs these full checks after the engine stops, not the engine while it works" in said


# -- criterion 3 ----------------------------------------------------------------


def test_a_progress_row_reaches_the_trace_while_the_engine_runs(workspace: pathlib.Path) -> None:
    def slow(tree: pathlib.Path) -> None:
        time.sleep(0.35)
        _write_note(tree)

    rows: list[dict[str, object]] = []
    quick = SandboxTimes(lease_s=900, engine_s=600, checks_s=120, git_s=60, progress_s=0.05)
    _deliver(_engine(FakeSandbox(run=_engine_in_room(slow)), rows, quick), workspace)
    assert len(rows) >= 3
    assert {row["kind"] for row in rows} == {"sandbox.progress"}
    assert PROGRESS_EVERY_S <= MAX_PROGRESS_GAP_S == 60
    with pytest.raises(ValueError, match="every 60"):
        SandboxTimes(lease_s=900, engine_s=600, checks_s=120, git_s=60, progress_s=61)


def test_engine_budget_checks_and_git_time_must_fit_under_the_lease() -> None:
    assert TIMES.engine_s + TIMES.checks_s + TIMES.git_s < TIMES.lease_s
    with pytest.raises(ValueError, match="not under the 900s lease"):
        SandboxTimes(lease_s=900, engine_s=780, checks_s=60, git_s=60)
