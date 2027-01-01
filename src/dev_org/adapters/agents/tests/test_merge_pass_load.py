"""The likeness memory loads the same answers after its split (issue #2553)."""

from __future__ import annotations

import ast
import json
from pathlib import Path

from dev_org.adapters.agents.quality_python import complexity
from dev_org.core.merge.gate import merge_pass
from dev_org.core.merge.gate.merge_pass import _load

_EMPTY: dict[str, object] = {"refused_at": {}, "labelled_at": {}, "view_diffs": {}, "announced": []}


def test_no_merge_pass_function_is_over_complexity_10() -> None:
    tree = ast.parse(Path(merge_pass.__file__).read_text(encoding="utf-8"))
    functions = [node for node in ast.walk(tree) if isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef))]
    over = {node.name: complexity(node) for node in functions if complexity(node) > 10}
    assert functions
    assert over == {}


def test_load_missing_file_starts_empty(tmp_path: Path) -> None:
    assert _load(tmp_path / "absent.json") == _EMPTY


def test_load_unreadable_file_starts_empty(tmp_path: Path) -> None:
    broken = tmp_path / "broken.json"
    broken.write_text("{not json", encoding="utf-8")
    listed = tmp_path / "list.json"
    listed.write_text("[1, 2]", encoding="utf-8")
    assert _load(broken) == _EMPTY
    assert _load(listed) == _EMPTY


def test_load_well_formed_record_keeps_every_part_as_text(tmp_path: Path) -> None:
    path = tmp_path / "state.json"
    record = {
        "refused_at": {"7": "abc"},
        "labelled_at": {"12": "def", 13: 5},
        "view_diffs": {"12": "digest"},
        "announced": [12, "14"],
    }
    path.write_text(json.dumps(record), encoding="utf-8")
    assert _load(path) == {
        "refused_at": {"7": "abc"},
        "labelled_at": {"12": "def", "13": "5"},
        "view_diffs": {"12": "digest"},
        "announced": ["12", "14"],
    }


def test_load_wrongly_shaped_parts_read_as_empty(tmp_path: Path) -> None:
    path = tmp_path / "state.json"
    path.write_text(json.dumps({"labelled_at": ["x"], "announced": {"a": 1}, "view_diffs": "x"}), "utf-8")
    assert _load(path) == _EMPTY
