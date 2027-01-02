"""Only the one scheduler takes a claim on an issue (RUN-R4, issue #6866).

Every delivery, one started by hand too, goes through the one scheduler,
and the loop is the only place that claims an issue. A claim is taken with
``attempt_claim.take``. This test reads every source file under
``src/dev_org`` and fails when a file outside the short list below calls
it, naming the file and the line. A new way to start a delivery must ask
the scheduler for one; it is never added to the list to get around it.
Test files are left out: they take claims in a temporary folder to prove
the claim itself.
"""

from __future__ import annotations

import ast
from pathlib import Path

ROOT = Path(__file__).resolve().parents[6]
SOURCE = ROOT / "src" / "dev_org"

ALLOWED = {
    "src/dev_org/core/delivery/steps/delivery/claim.py": (
        "Every attempt the scheduler starts, whether the loop picked it or a person asked for it, takes its"
        " claim here, inside the delivery runner the scheduler calls."
    ),
    "src/dev_org/entries/commands/diagnose/diagnosis_wiring.py": (
        "The loop's failure diagnosis holds an issue in its own claim folder while its session runs, telling"
        " the scheduler to start nothing there, and never starts a delivery itself."
    ),
}


def _calls_take(node: ast.AST) -> bool:
    """Whether ``node`` reads ``attempt_claim.take``."""
    if not isinstance(node, ast.Attribute) or node.attr != "take":
        return False
    return isinstance(node.value, ast.Name) and node.value.id == "attempt_claim"


def _imports_take(node: ast.AST) -> bool:
    """Whether ``node`` imports ``take`` straight from the claim module."""
    if not isinstance(node, ast.ImportFrom) or not (node.module or "").endswith("attempt_claim"):
        return False
    return "take" in {alias.name for alias in node.names}


def _takes(tree: ast.AST) -> list[int]:
    """The lines where a tree calls ``attempt_claim.take`` or imports ``take`` from it."""
    nodes = [node for node in ast.walk(tree) if isinstance(node, (ast.expr, ast.stmt))]
    return [node.lineno for node in nodes if _calls_take(node) or _imports_take(node)]


def _claimers(folder: Path, root: Path) -> list[str]:
    """Each ``file:line`` under ``folder`` that takes a claim, tests left out."""
    found: list[str] = []
    for path in sorted(folder.rglob("*.py")):
        name = path.relative_to(root).as_posix()
        if "tests" in path.relative_to(folder).parts or name in ALLOWED:
            continue
        text = path.read_text(encoding="utf-8")
        if "attempt_claim" in text:
            found.extend(f"{name}:{line}" for line in _takes(ast.parse(text, filename=name)))
    return found


def test_only_the_named_ways_into_the_scheduler_take_a_claim() -> None:
    claimers = _claimers(SOURCE, ROOT)
    assert claimers == [], (
        "these places take an issue claim outside the one scheduler (RUN-R4); "
        f"ask the scheduler for a delivery instead: {', '.join(claimers)}"
    )


def test_every_allowed_file_still_takes_a_claim_and_says_why() -> None:
    for name, reason in ALLOWED.items():
        tree = ast.parse((ROOT / name).read_text(encoding="utf-8"))
        assert _takes(tree), f"{name} no longer takes a claim; remove it from the list"
        assert ". " not in reason, f"{name}: give one sentence"
        assert reason.endswith("."), f"{name}: end the sentence"


def test_a_third_command_taking_a_claim_is_named_by_file_and_line(tmp_path: Path) -> None:
    folder = tmp_path / "src" / "dev_org"
    (folder / "tests").mkdir(parents=True)
    (folder / "rogue.py").write_text(
        "from dev_org.core.delivery.attempts import attempt_claim\n\nattempt_claim.take(root)\n",
        encoding="utf-8",
    )
    (folder / "bare.py").write_text(
        "from dev_org.core.delivery.attempts.attempt_claim import take\n", encoding="utf-8"
    )
    (folder / "reader.py").write_text("attempt_claim.live_holder(root, 'GH-1')\n", encoding="utf-8")
    (folder / "tests" / "test_claim.py").write_text("attempt_claim.take(root)\n", encoding="utf-8")

    assert _claimers(folder, tmp_path) == ["src/dev_org/bare.py:1", "src/dev_org/rogue.py:3"]


def test_the_attempts_guide_names_the_check_and_sends_new_callers_to_the_scheduler() -> None:
    guide = (Path(__file__).resolve().parents[1] / "AGENTS.md").read_text(encoding="utf-8")
    prose = " ".join(guide.split())
    assert "attempts/tests/test_one_scheduler_claims.py" in prose
    assert "must be a request to the scheduler" in prose
    assert "Never add a new caller to that list to get around the test" in prose
