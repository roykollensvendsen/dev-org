"""The engine's task text names a full folder before the engine adds a file there (issue #6593).

PR #6590 (issue #6562) added a file to `src/dev_org/core/delivery/steps/delivery`, which held 53
entries, the most its allowance lets it hold; the local check found it only after
the engine had used up its time. The mandate now names such a folder first.
"""

from __future__ import annotations

from types import SimpleNamespace
from typing import TYPE_CHECKING

from dev_org.core.delivery.attempts import retry_failures
from dev_org.core.delivery.steps.delivery.attempt import AttemptMixin, _Run
from dev_org.core.observe.quality.quality.folder_size import ALLOWED
from dev_org.foundation.state.models import Attempt, Task

if TYPE_CHECKING:
    from pathlib import Path

    import pytest

FULL = "this folder is full: add no new file here"
#: The delivery runner's folder and the quality folder, in the layer folders of ADR-DEV-047.
DELIVERY = "src/dev_org/core/delivery/steps/delivery"
QUALITY = "src/dev_org/core/observe/quality/quality"


def _checkout(root: Path, folders: dict[str, int]) -> Path:
    """A checkout whose source folders hold the given number of files each."""
    for folder, count in folders.items():
        (root / folder).mkdir(parents=True, exist_ok=True)
        for index in range(count):
            (root / folder / f"m{index}.py").write_text("")
    return root


def _mandate(root: Path, files: list[str], monkeypatch: pytest.MonkeyPatch, comments: str = "") -> str:
    """The mandate the attempt gives its engine for an issue whose expected files are ``files``."""
    monkeypatch.setattr(retry_failures, "note", lambda *_: "")
    body = "## Why\n\nx\n\n## Expected files\n\n" + "".join(f"- {name}\n" for name in files)
    task = Task(id="t-GH-7", organization_id="o", project_id="p", external_id="GH-7", title="t")
    run = _Run("GH-7", "t", {"title": "t", "body": body}, task, Attempt(id="a-1", task_id=task.id), "b")
    runner = SimpleNamespace(
        architecture_directive=lambda: "",
        _active_dir=lambda: root,
        _git=None,
        _continued_pr=None,
        _operator_comments=lambda _run: comments,
    )
    return str(vars(AttemptMixin)["_mandate"](runner, run, ""))


def test_a_new_file_in_the_full_delivery_folder_is_warned_of_as_pr_6590_was_not(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    root = _checkout(tmp_path, {DELIVERY: ALLOWED[DELIVERY.removeprefix("src/")]})
    mandate = _mandate(root, [f"{DELIVERY}/operator_comments.py"], monkeypatch)
    assert f"`{DELIVERY}`: {FULL}" in mandate


def test_a_folder_with_room_is_not_named(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    root = _checkout(tmp_path, {QUALITY: 25, DELIVERY: 52})
    files = [f"{QUALITY}/folder_size.py", f"{DELIVERY}/attempt.py"]
    assert FULL not in _mandate(root, files, monkeypatch)


def test_a_folder_off_the_list_is_full_at_thirty(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    root = _checkout(tmp_path, {QUALITY: 30, f"{QUALITY}/tests": 40})
    files = [f"{QUALITY}/new.py", f"{QUALITY}/tests/test_new.py", "tests/x.py"]
    mandate = _mandate(root, files, monkeypatch)
    assert mandate.count(FULL) == 1
    assert f"`{QUALITY}`: {FULL}" in mandate


def test_the_operator_comments_reach_the_mandate_beside_the_full_folder_note(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """The stand-in runner answers the comment step, whose absence turned main red (issue #6620)."""
    root = _checkout(tmp_path, {DELIVERY: ALLOWED[DELIVERY.removeprefix("src/")]})
    files = [f"{DELIVERY}/new.py"]
    mandate = _mandate(root, files, monkeypatch, comments="\n\nOperator: keep it small.\n")
    assert "Operator: keep it small." in mandate
    assert f"`{DELIVERY}`: {FULL}" in mandate
