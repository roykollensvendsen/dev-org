"""The quality measure's own tests lie beside its code, not in the shared folder (issue #6604)."""

from __future__ import annotations

from pathlib import Path

from dev_org.entries.commands import tests_owners

HERE = Path(__file__).resolve().parent
ROOT = HERE.parents[6]
MOVED = "test_architecture_improvement_skill.py"


def test_the_improvement_skill_test_is_not_back_in_the_shared_folder() -> None:
    listed = {entry["path"] for entry in tests_owners.report(ROOT)["files"]}
    assert listed, "the owners report lists no test file at all"
    assert f"tests/{MOVED}" not in listed
    assert (HERE / MOVED).is_file()
