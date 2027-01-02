"""Every way an attempt ends keeps the engine's work and gives the claim back (RUN-R2, issue #6867).

RUN-R2 says no exit path, a crash or a refusal included, loses work or keeps a
claim. :data:`KILL_TESTS` is the table of kill tests: one row for every ending
in :data:`endings.EXIT_PATHS` and for every kind of delivery error. Each row
runs one whole ``deliver`` in a real git working copy with a bare origin, has
the engine commit a step and then ends the delivery on that row's path. The
test then finds the engine's commit on the delivery branch, under a
``partial/`` tag, or on main for the ending that found the work there, and
finds no live claim on the issue.
"""

from __future__ import annotations

import pathlib
import subprocess
from dataclasses import dataclass, field
from typing import TYPE_CHECKING, Any, cast

import pytest

from dev_org.adapters.agents.protocol import DeliveryPartialError, EngineError
from dev_org.core.delivery.attempts import attempt_claim
from dev_org.core.delivery.steps.delivery import DeliveryRunner, endings
from dev_org.core.delivery.steps.delivery.tests.test_partial_delivery_is_a_labelled_draft import (
    _commit_step,
    _Gateway,
    _repo,
)
from dev_org.model.contracts import delivery_error
from dev_org.model.contracts.delivery_error import DeliveryError, DeliveryRefusedError, MissingToolError

if TYPE_CHECKING:
    from collections.abc import Callable

ISSUE = "GH-6867"

#: Where an ending may keep the work: the delivery branch, or a ``partial/`` tag.
ON_BRANCH_OR_TAG = ("refs/heads/devorg", "refs/tags/partial")

#: The file the engine's step writes, found again wherever the work was kept.
STEP = "docs/step.md"


def _git(where: pathlib.Path, *args: str) -> str:
    """Run git in a folder and return stdout; a failure is a test error."""
    done = subprocess.run(["git", *args], cwd=where, capture_output=True, text=True, check=False)
    assert done.returncode == 0, done.stderr
    return done.stdout


@dataclass
class _Rig:
    """A working copy, a claims folder and what the delivery left behind."""

    work: pathlib.Path
    claims: pathlib.Path
    trees: pathlib.Path
    heads: list[str] = field(default_factory=list)
    held: list[bool] = field(default_factory=list)
    events: list[dict[str, Any]] = field(default_factory=list)

    def note_claim(self) -> None:
        """Record whether a live attempt holds the issue right now."""
        self.held.append(attempt_claim.live_holder(self.claims, ISSUE) is not None)

    def runner(self, engine: object, steps: dict[str, object] | None = None) -> DeliveryRunner:
        """A runner bound to this rig and ``engine``, with ``steps`` put in place of its own."""
        runner = DeliveryRunner(
            workspace=self.work,
            gateway=cast("Any", _Gateway()),
            engine=cast("Any", engine),
            engine_budget_s=60,
            worktrees_root=self.trees,
            event_sink=self.events.append,
        )
        runner.claims_root = self.claims
        for name, step in (steps or {}).items():
            setattr(runner, name, step)
        return runner


class _Engine:
    """An engine that commits one step, notes the claim, then does what its row says."""

    def __init__(self, rig: _Rig, then: Callable[[_Rig, str], None] | None) -> None:
        self.rig = rig
        self.then = then

    def deliver_issue(self, task: object, attempt: object, mandate: str, budget: str, workspace: str) -> str:
        """Commit a step and hand the head to the row's ending."""
        del task, attempt, mandate, budget
        head = _commit_step(workspace)
        self.rig.heads.append(head)
        self.rig.note_claim()
        if self.then is not None:
            self.then(self.rig, head)
        return head


def _raising(error: Callable[[str], BaseException]) -> Callable[[_Rig, str], None]:
    """An ending that raises the error ``error`` makes from the engine's head."""

    def then(_rig: _Rig, head: str) -> None:
        raise error(head)

    return then


def _land_on_main(rig: _Rig, head: str) -> None:
    """Put the engine's commit on main through a merge, as another delivery would."""
    _git(rig.work, "merge", "--no-ff", "-m", "Merge the docs", head)
    _git(rig.work, "push", "origin", "HEAD:main")


def _deliver(rig: _Rig, then: Callable[[_Rig, str], None] | None) -> object:
    """Run one delivery whose engine ends as ``then`` says; its summary or its error."""
    try:
        return rig.runner(_Engine(rig, then)).deliver(external_id=ISSUE)
    except DeliveryError as error:
        return error


def _stop_at_prepare(rig: _Rig) -> object:
    """A first delivery leaves work on the branch; the next one is refused before its engine runs."""
    _deliver(rig, None)

    def refuse(*_args: object, **_kwargs: object) -> None:
        rig.note_claim()
        message = "the workspace is not ready"
        raise DeliveryError(message)

    engine = _Engine(rig, _raising(lambda _: AssertionError("no engine may run")))
    runner = rig.runner(engine, {"_ensure_clean_workspace": refuse})
    try:
        return runner.deliver(external_id=ISSUE)
    except DeliveryError as error:
        return error


@dataclass(frozen=True)
class KillTest:
    """One row: how the delivery is ended, what its ending says, and where its work is found after."""

    end: Callable[[_Rig], object]
    says: str
    kept_in: tuple[str, ...] = ON_BRANCH_OR_TAG


def _ending(then: Callable[[_Rig, str], None] | None) -> Callable[[_Rig], object]:
    """A row's way to end: one delivery whose engine commits, then ends as ``then`` says."""
    return lambda rig: _deliver(rig, then)


#: The table of kill tests: one row for every ending and every kind of delivery error.
KILL_TESTS: dict[str, KillTest] = {
    "opened": KillTest(_ending(None), "opened a pull request"),
    "opened_draft": KillTest(
        _ending(_raising(lambda head: DeliveryPartialError(head, reason="out of time"))),
        "opened a draft pull request",
    ),
    "already_on_main": KillTest(_ending(_land_on_main), "already on main", kept_in=("refs/heads/main",)),
    "stopped_at_prepare": KillTest(_stop_at_prepare, "the workspace is not ready"),
    "engine_failed": KillTest(
        _ending(_raising(lambda _: EngineError("the session broke off"))), "the engine could not deliver"
    ),
    "provider_refused": KillTest(
        _ending(_raising(lambda _: EngineError("insufficient credit"))), "stopped: the provider refused"
    ),
    "crashed": KillTest(
        _ending(_raising(lambda _: RuntimeError("the channel closed"))), "the delivery ended without"
    ),
    "DeliveryError": KillTest(_ending(_raising(lambda _: DeliveryError("the checks failed"))), "the checks"),
    "DeliveryRefusedError": KillTest(
        _ending(_raising(lambda _: DeliveryRefusedError("refused", "no key", "set the key"))), "refused"
    ),
    "MissingToolError": KillTest(
        _ending(_raising(lambda _: MissingToolError("ruff", "/usr/bin"))), "the checks did not start"
    ),
}


def _error_kinds() -> list[str]:
    """The name of every kind of delivery error the contracts define."""
    found = vars(delivery_error).items()
    return [name for name, value in found if isinstance(value, type) and issubclass(value, DeliveryError)]


def _missing_rows() -> list[str]:
    """Every ending and kind of delivery error that has no row in the table."""
    return [name for name in (*endings.EXIT_PATHS, *_error_kinds()) if name not in KILL_TESTS]


def test_every_ending_and_error_kind_has_a_kill_test() -> None:
    """AC1: the table has a row for every ending and every kind of delivery error."""
    missing = _missing_rows()
    assert missing == [], f"no kill test in KILL_TESTS for: {', '.join(missing)}"


def test_a_new_ending_without_a_row_is_named(monkeypatch: pytest.MonkeyPatch) -> None:
    """AC1: an ending added without its row is named by the check."""
    monkeypatch.setattr(endings, "EXIT_PATHS", (*endings.EXIT_PATHS, "timed_out_twice"))
    monkeypatch.setattr(
        delivery_error, "NewKindError", type("NewKindError", (DeliveryError,), {}), raising=False
    )
    assert _missing_rows() == ["timed_out_twice", "NewKindError"]


def _holders(rig: _Rig, kept_in: tuple[str, ...]) -> list[str]:
    """The refs among ``kept_in`` whose tree holds the engine's step.

    The file is looked for rather than the commit, because the runner may
    rewrite the engine's commit messages, which changes its id.
    """
    refs = _git(rig.work, "for-each-ref", "--format=%(refname)", *kept_in).split()
    return [ref for ref in refs if _has_step(rig.work, ref)]


def _has_step(work: pathlib.Path, ref: str) -> bool:
    """Whether ``ref`` holds the file the engine's step wrote."""
    done = subprocess.run(
        ["git", "cat-file", "-e", f"{ref}:{STEP}"], cwd=work, capture_output=True, check=False
    )
    return done.returncode == 0


@pytest.mark.parametrize("name", list(KILL_TESTS))
def test_every_end_keeps_the_work_and_releases_the_claim(tmp_path: pathlib.Path, name: str) -> None:
    """AC2: the delivery ended on this path; its work is kept and its claim released."""
    rig = _Rig(_repo(tmp_path), tmp_path / "claims", tmp_path / "trees")
    row = KILL_TESTS[name]

    row.end(rig)

    assert rig.heads, "the engine made no commit to keep"
    assert rig.held, "nothing looked at the claim while the delivery ran"
    assert all(rig.held), "the claim was not held while the delivery ran"
    assert _holders(rig, row.kept_in), f"the engine's work is lost on {name}"
    assert attempt_claim.live_holder(rig.claims, ISSUE) is None, f"the claim is kept on {name}"
    ended = [e["payload"] for e in rig.events if e["event_type"] == "delivery.ended"]
    assert str(ended[-1]["reason"]).startswith(row.says), f"{name} ended on another path: {ended[-1]}"


def test_the_module_guide_names_the_table_and_its_rule() -> None:
    """AC3: the delivery module's guide names the table and asks for a row with each new ending."""
    guide = (pathlib.Path(endings.__file__).parent / "AGENTS.md").read_text()
    assert "`KILL_TESTS`" in guide
    assert "tests/test_every_end_keeps_work.py" in guide
    assert "added together with its row" in guide
