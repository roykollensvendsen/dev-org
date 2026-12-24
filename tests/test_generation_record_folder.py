"""A generation's record lives in its own folder, and the old addresses only pass it on (issue #3860)."""

from __future__ import annotations

import ast
import pathlib
from typing import TYPE_CHECKING

from dev_org.state import generations, record, record_check, record_scorecard
from dev_org.state.generation_record import check, scorecard, text

if TYPE_CHECKING:
    from types import ModuleType

FOLDER = "dev_org.state.generation_record"


def _imported(module: ModuleType) -> set[str]:
    tree = ast.parse(pathlib.Path(str(module.__file__)).read_text(encoding="utf-8"))
    return {node.module for node in ast.walk(tree) if isinstance(node, ast.ImportFrom) and node.module}


def test_the_record_files_import_each_other_at_the_new_address() -> None:
    assert f"{FOLDER}.check" in _imported(text)
    assert f"{FOLDER}.scorecard" in _imported(text)
    assert f"{FOLDER}.check" in _imported(scorecard)
    for module in (text, check, scorecard):
        old = {"dev_org.state.record", "dev_org.state.record_check", "dev_org.state.record_scorecard"}
        assert not _imported(module) & old


def test_the_generations_module_takes_the_record_from_the_new_folder() -> None:
    assert FOLDER in _imported(generations)
    assert "dev_org.state.record" not in _imported(generations)


def test_the_old_modules_only_pass_on_the_new_folders_names() -> None:
    new = {name: getattr(module, name) for module in (scorecard, check, text) for name in vars(module)}
    for old in (record, record_check, record_scorecard):
        assert [name for name in old.__all__ if getattr(old, name) is not new.get(name)] == []
        assert _imported(old) <= {"__future__", f"{FOLDER}.text", f"{FOLDER}.check", f"{FOLDER}.scorecard"}
