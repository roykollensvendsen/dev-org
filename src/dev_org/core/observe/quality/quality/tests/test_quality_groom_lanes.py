"""Up to four cleanup issues stay open, never two on the same files (issue #3655)."""

from __future__ import annotations

from typing import Any

from dev_org.core.observe.quality.quality import groom as quality_groom
from dev_org.core.observe.quality.quality.groom import Board, OpenCleanup


def _complex(name: str, n: int) -> dict[str, Any]:
    return {
        "module": name,
        "over_10": n,
        "files_over_800": 1,
        "upward_imports": 0,
        "in_cycle": False,
        "grades": {"complexity": "D", "coupling": "A", "size": "D"},
    }


def _doc(*modules: dict[str, Any]) -> dict[str, Any]:
    grades = {"complexity": "D", "coupling": "B", "size": "A"}
    return {"commit": "abc123", "system": {"grades": grades}, "modules": list(modules)}


def _expected(body: str) -> str:
    return body.split("## Expected files\n\n- ", 1)[1].splitlines()[0]


def _groom(doc: dict[str, Any], changes: dict[str, int], *open_issues: OpenCleanup) -> list[tuple[str, str]]:
    filed: list[tuple[str, str]] = []
    board = Board(
        open_issues=list(open_issues), file=lambda t, b, _p: filed.append((t, b)), close=lambda *_: None
    )
    quality_groom.groom(doc, changes, {}, board)
    return filed


def test_five_findings_give_four_open_issues_with_no_overlapping_files() -> None:
    doc = _doc(*(_complex(f"core.m{i}", 3) for i in range(5)))
    filed = _groom(doc, {"core.m4": 9, "core.m3": 5})
    assert len(filed) == 4
    files = [_expected(body) for _title, body in filed]
    assert len(set(files)) == 4
    assert files[:2] == ["the files of core.m4", "the files of core.m3"]  # recent changes first


def test_a_module_an_open_issue_already_expects_to_change_is_skipped() -> None:
    doc = _doc(_complex("core.a", 3), _complex("core.b", 3))
    open_size = OpenCleanup(7, f"{quality_groom.CLEANUP_MARKER}\n{quality_groom.key_line('size|core.a|')}\n")
    filed = _groom(doc, {"core.a": 9}, open_size)
    assert [title for title, _body in filed] == ["Clean up complexity in core.b"]
