"""A new module nobody imports keeps its issue open (issue #1532).

On 18 Dec a delivery added a module that only its tests imported, its report
did not say so, and its issue closed with the main criterion unmet. These
tests show that dev-org reads the diff itself: an added module under
``src/dev_org`` that no non-test module imports files the "Wire in" follow-up,
an imported one does not, and an entry point the issue names is never reported.
"""

from __future__ import annotations

from typing import TYPE_CHECKING

from dev_org.core.delivery.steps.delivery.tests.test_pr_body_refused import CHECKED
from dev_org.core.delivery.steps.delivery.tests.test_unwired_followup import WIRED_REPORT, _Board
from dev_org.core.delivery.steps.delivery.unwired import UNWIRED_EVENT, unimported_modules
from dev_org.model.board.lifecycle import attempt_outcome

if TYPE_CHECKING:
    import pathlib


def _tree(root: pathlib.Path, files: dict[str, str]) -> pathlib.Path:
    """Write a small source tree under ``root`` and return it."""
    for path, text in files.items():
        target = root / path
        target.parent.mkdir(parents=True, exist_ok=True)
        target.write_text(text, encoding="utf-8")
    return root


class _DiffBoard(_Board):
    """The body writer over a fake tree, whose branch adds the given files."""

    def __init__(self, root: pathlib.Path, added: list[str]) -> None:
        """Remember the tree and the fake diff."""
        super().__init__()
        self.root, self.added = root, added

    def _active_dir(self) -> pathlib.Path:
        return self.root

    def _git(self, *args: str) -> str:
        return "\n".join(self.added) if "--diff-filter=A" in args else ""

    def wire(self, external_id: str) -> str | None:
        """Run the follow-up step on a complete delivery of ``external_id``, as the runner does."""
        outcome = attempt_outcome(evidence=(CHECKED,))
        return self._unwired(external_id, "Refill the backlog", WIRED_REPORT, outcome, ("deliver/x", {}))


def test_an_unimported_new_module_files_the_followup(tmp_path: pathlib.Path) -> None:
    """AC1: a module only a test imports files "Wire in"; an imported one is left out."""
    root = _tree(
        tmp_path,
        {
            "src/dev_org/core/backlog_refill.py": "def refill() -> None: ...\n",
            "src/dev_org/core/used.py": "def go() -> None: ...\n",
            "src/dev_org/core/runner.py": "def run() -> None:\n    from dev_org.core import used\n",
            "tests/test_backlog_refill.py": "from dev_org.core.backlog_refill import refill\n",
        },
    )
    added = ["src/dev_org/core/backlog_refill.py", "src/dev_org/core/used.py", "tests/test_backlog_refill.py"]
    board = _DiffBoard(root, added)

    followup = board.wire("GH-1520")

    assert followup == "1460"
    (issue,) = board.filed
    assert "src/dev_org/core/backlog_refill.py is not imported" in str(issue["body"])
    assert "used.py" not in str(issue["body"])
    (event,) = [e for e in board.events if e["event_type"] == UNWIRED_EVENT]
    assert event["payload"]["followup"] == "1460"  # type: ignore[index]


def test_an_imported_new_module_files_nothing(tmp_path: pathlib.Path) -> None:
    """AC1: a module imported at load, or by a relative import, is wired and files nothing."""
    root = _tree(
        tmp_path,
        {
            "src/dev_org/core/a.py": "X = 1\n",
            "src/dev_org/core/b.py": "Y = 2\n",
            "src/dev_org/cli.py": "from dev_org.core.a import X\n",
            "src/dev_org/core/c.py": "from .b import Y\n",
        },
    )
    board = _DiffBoard(root, ["src/dev_org/core/a.py", "src/dev_org/core/b.py"])

    assert board.wire("GH-1") is None

    assert board.filed == []


def test_an_entry_point_the_issue_names_is_not_reported(tmp_path: pathlib.Path) -> None:
    """AC2: a command and a module a ``module.toml`` provides, named in expected files, are not reported."""
    toml = '[module]\nprovides = [{ contract = "g", names = ["dev_org.adapters.gateway.port"] }]\n'
    root = _tree(
        tmp_path,
        {
            "src/dev_org/entries/commands/refill.py": "def main() -> None: ...\n",
            "src/dev_org/adapters/gateway/port.py": "class Port: ...\n",
            "src/dev_org/adapters/gateway/module.toml": toml,
            "src/dev_org/core/loose.py": "Z = 3\n",
        },
    )
    added = [
        "src/dev_org/entries/commands/refill.py",
        "src/dev_org/adapters/gateway/port.py",
        "src/dev_org/core/loose.py",
    ]
    expected = ["src/dev_org/entries/commands/refill.py", "src/dev_org/adapters/gateway/port.py"]

    assert unimported_modules(root, added, expected) == ("src/dev_org/core/loose.py",)
    assert unimported_modules(root, added[:1], ()) == ("src/dev_org/entries/commands/refill.py",)
