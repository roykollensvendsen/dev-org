"""A conflict on the delivery's own branch goes back to the engine for one turn (issue #1075).

On 16 December a delivery stopped because rebasing its branch onto main
conflicted on two small hunks a person resolved in two minutes. Now dev-org
hands the engine one turn in the conflicted working tree. A stand-in engine
shows both ends: a resolved conflict lets the delivery go on to its checks,
and an unresolved one is undone and stops with the committed work tagged.
"""

from __future__ import annotations

import pathlib
import subprocess
from operator import methodcaller
from types import SimpleNamespace
from typing import Any

import pytest

from dev_org.core.delivery.steps.delivery import DeliveryError, DeliveryRunner
from dev_org.core.delivery.steps.delivery.tests.test_delivery import FakeBoard, FakeGateway, FakeGit
from dev_org.core.delivery.workspace.workspace import rebase
from dev_org.core.merge.gate.rebase_handback import files_with_markers, handback_mandate

BRANCH = "devorg/1075-handback"


def _git(where: pathlib.Path, *args: str) -> str:
    done = subprocess.run(["git", *args], cwd=where, capture_output=True, text=True, check=False)
    assert done.returncode == 0, done.stderr
    return done.stdout


class StandInEngine:
    """An engine double that either resolves the conflict, keeping both sides, or leaves it."""

    def __init__(self, *, resolve: bool) -> None:
        self.resolve = resolve
        self.mandates: list[str] = []

    def deliver_issue(self, task: object, attempt: object, mandate: str, budget: str, workspace: str) -> str:
        del task, attempt, budget
        self.mandates.append(mandate)
        where = pathlib.Path(workspace)
        if self.resolve:
            (where / "service.py").write_text("import new_name\nimport extra\n")
            _git(where, "add", "service.py")
            _git(where, "-c", "core.editor=true", "rebase", "--continue")
        return ""


def _conflicted(tmp_path: pathlib.Path) -> pathlib.Path:
    """A workspace whose delivery branch conflicts with a main that moved on origin."""
    origin = tmp_path / "origin.git"
    _git(tmp_path, "init", "--bare", "-b", "main", str(origin))
    work = tmp_path / "work"
    work.mkdir()
    _git(work, "init", "-b", "main")
    _git(work, "config", "user.email", "test@dev-org.local")
    _git(work, "config", "user.name", "dev-org test")
    _git(work, "remote", "add", "origin", str(origin))
    (work / "service.py").write_text("import old_name\n")
    _git(work, "add", ".")
    _git(work, "commit", "-m", "init")
    _git(work, "push", "-u", "origin", "main")
    _git(work, "checkout", "-b", BRANCH)
    (work / "service.py").write_text("import old_name\nimport extra\n")
    _git(work, "commit", "-am", "feat: add the extra import")
    other = tmp_path / "other"
    _git(tmp_path, "clone", str(origin), str(other))
    _git(other, "config", "user.email", "test@dev-org.local")
    _git(other, "config", "user.name", "dev-org test")
    (other / "service.py").write_text("import new_name\n")
    _git(other, "commit", "-am", "refactor: rename the module")
    _git(other, "push", "origin", "main")
    return work


def _runner(work: pathlib.Path, engine: StandInEngine) -> DeliveryRunner:
    gateway = FakeGateway(board=FakeBoard(title="Handback"), git=FakeGit())
    return DeliveryRunner(workspace=work, gateway=gateway, engine=engine, engine_budget_s=30)


def _identity() -> tuple[Any, Any]:
    return SimpleNamespace(id="t-GH-1075", external_id="GH-1075"), SimpleNamespace(id="a-1")


def test_a_resolved_conflict_continues_to_the_checks(tmp_path: pathlib.Path) -> None:
    """AC1, AC3: the engine gets one turn naming the files; its resolution is kept on main."""
    work = _conflicted(tmp_path)
    engine = StandInEngine(resolve=True)
    task, attempt = _identity()
    host = methodcaller("_rebase_host")(_runner(work, engine))
    rebase.rebase_onto_main(host, branch=BRANCH, task=task, attempt=attempt, budget=30)
    assert len(engine.mandates) == 1
    assert "service.py" in engine.mandates[0]
    assert "intent of both sides" in engine.mandates[0]
    assert (work / "service.py").read_text() == "import new_name\nimport extra\n"
    assert _git(work, "merge-base", "origin/main", "HEAD") == _git(work, "rev-parse", "origin/main")


def test_an_unresolved_conflict_stops_with_the_work_tagged(tmp_path: pathlib.Path) -> None:
    """AC2, AC3: a turn that leaves the rebase stopped is aborted; the work is kept as a tag."""
    work = _conflicted(tmp_path)
    before = _git(work, "rev-parse", "HEAD").strip()
    runner = _runner(work, StandInEngine(resolve=False))
    task, attempt = _identity()
    with pytest.raises(DeliveryError, match="conflicted"):
        rebase.rebase_onto_main(
            methodcaller("_rebase_host")(runner), branch=BRANCH, task=task, attempt=attempt, budget=30
        )
    assert not (work / ".git" / "rebase-merge").exists()
    assert _git(work, "rev-parse", "HEAD").strip() == before
    note = methodcaller("_keep_partial_tag", branch=BRANCH, external_id="GH-1075")(runner)
    tag = note.removeprefix("committed work kept as tag ").removesuffix(".")
    assert _git(work, "rev-parse", f"{tag}^{{commit}}").strip() == before


class _StopAfterRepublishError(Exception):
    """Ends the attempt once the hand-back's republish steps have run."""


def _main_moves_on(tmp_path: pathlib.Path, name: str) -> str:
    """Land a commit on origin's main from another clone; its sha."""
    other = tmp_path / f"clone-{name}"
    _git(tmp_path, "clone", str(tmp_path / "origin.git"), str(other))
    _git(other, "config", "user.email", "test@dev-org.local")
    _git(other, "config", "user.name", "dev-org test")
    (other / f"{name}.py").write_text("x = 1\n")
    _git(other, "add", ".")
    _git(other, "commit", "-m", f"feat: add {name}")
    _git(other, "push", "origin", "main")
    return _git(other, "rev-parse", "HEAD").strip()


def test_a_hand_back_fix_is_rebased_onto_the_latest_main(
    tmp_path: pathlib.Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Issue #2152 AC1: a main commit landing after the first rebase is in the republished head."""
    work = _conflicted(tmp_path)
    _git(work, "fetch", "origin")
    _git(work, "reset", "--hard", "origin/main")  # no conflict here: only main moves on
    (work / "service.py").write_text("import new_name\nimport extra\n")
    _git(work, "commit", "-am", "feat: add the extra import")
    runner = _runner(work, StandInEngine(resolve=False))
    seen: dict[str, str] = {}

    def fake_hand_back(verification: object, **steps: Any) -> dict[str, object]:
        del verification
        seen["late"] = _main_moves_on(tmp_path, "late_check")  # main gains a check meanwhile
        for step in steps["republish"]:
            step()
        raise _StopAfterRepublishError

    delivery = "dev_org.core.delivery.steps.delivery.attempt"  # where the attempt runs (issue #2326)
    monkeypatch.setattr(f"{delivery}.hand_back_red_checks", fake_hand_back)
    monkeypatch.setattr(f"{delivery}.refuse_strays", lambda *_a, **_k: None)
    monkeypatch.setattr(f"{delivery}.rewrite_generated", lambda *_a, **_k: [])
    monkeypatch.setattr(f"{delivery}.history_rewrite.mend_delivery_messages", lambda *_a, **_k: None)
    for name in ("_push", "_retrail", "_verify", "_mending"):
        monkeypatch.setattr(runner, name, lambda *_a, **_k: {})
    task, attempt = _identity()
    with pytest.raises(_StopAfterRepublishError):
        methodcaller(
            "_run_attempt",
            external_id="GH-2152",
            title="Catch up",
            issue={"body": "b"},
            task=task,
            attempt=attempt,
            branch=BRANCH,
        )(runner)
    assert _git(work, "rev-parse", "HEAD").strip() != seen["late"]
    assert _git(work, "merge-base", seen["late"], "HEAD").strip() == seen["late"]


def test_the_markers_check_names_only_files_still_conflicted(tmp_path: pathlib.Path) -> None:
    """AC2: a file with a marker line left is named; a clean one is not."""
    (tmp_path / "a.py").write_text("<<<<<<< HEAD\nx\n=======\ny\n>>>>>>> other\n")
    (tmp_path / "b.py").write_text("x = '<<<<<<< not at line start'\n")
    assert files_with_markers(tmp_path, ("a.py", "b.py", "gone.py")) == ("a.py",)
    assert "- a.py" in handback_mandate(("a.py",), base="origin/main")
