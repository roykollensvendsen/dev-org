"""The slice parser's own tests lie beside its code, not in the shared folder (issue #6700)."""

from __future__ import annotations

from pathlib import Path

from dev_org.entries.commands import tests_owners

HERE = Path(__file__).resolve().parent
ROOT = HERE.parents[4]
MOVED = ("test_slice_parser.py", "test_slice_parser_two_prio_labels.py")


def test_the_parser_tests_lie_beside_the_parser() -> None:
    assert (HERE.parent / "slice_parser.py").is_file()
    assert [name for name in MOVED if not (HERE / name).is_file()] == []


def test_the_owners_list_names_no_parser_test_in_the_shared_folder() -> None:
    listed = {entry["path"] for entry in tests_owners.report(ROOT)["files"]}
    assert listed, "the owners report lists no test file at all"
    assert listed.isdisjoint(f"tests/{name}" for name in MOVED)
