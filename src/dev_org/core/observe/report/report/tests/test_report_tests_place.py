"""The iteration report's tests lie in the report folder, not the shared one (issue #6064)."""

from __future__ import annotations

from pathlib import Path

from dev_org.entries.commands import tests_owners

HERE = Path(__file__).parent
ROOT = HERE.parents[4]
MOVED = ("test_report.py", "test_iteration_report.py", "test_defects.py")


def test_no_moved_report_test_is_back_in_the_shared_folder() -> None:
    paths = {entry["path"] for entry in tests_owners.report(ROOT)["files"]}
    back = sorted(paths & {f"tests/{name}" for name in MOVED})
    assert back == [], f"move these back into {HERE.relative_to(ROOT)}: {back}"
    assert all((HERE / name).is_file() for name in MOVED)
