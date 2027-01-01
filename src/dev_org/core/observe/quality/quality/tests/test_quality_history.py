"""The quality history keeps every module, so trends go deep (issue #1718)."""

from __future__ import annotations

import argparse
import pathlib
from datetime import UTC, datetime, timedelta
from typing import TYPE_CHECKING, Any

from dev_org.adapters.agents.quality_python import PythonAdapter
from dev_org.core.observe.quality.quality import history as quality_history
from dev_org.core.observe.quality.quality.profile import CLEAN
from dev_org.entries.commands import quality as quality_cmd
from dev_org.model.contracts.adapter_contracts.language import FileFacts, FunctionFacts

if TYPE_CHECKING:
    from pathlib import Path

    import pytest

NOW = datetime(2026, 12, 19, 12, tzinfo=UTC)


def _row(module: str, lines: int) -> dict[str, Any]:
    return {
        "module": module,
        "grade": "A",
        "lines": lines,
        "cc_max": 3,
        "over_10": 0,
        "functions_over_80": 0,
        "coverage": None,
    }


def _doc(commit: str, when: datetime, modules: dict[str, int]) -> dict[str, Any]:
    return {
        "commit": commit,
        "measured_at": when.isoformat(timespec="seconds"),
        "profile": "clean",
        "layers": [{"layer": "core", "lines": 1}],
        "system": {"lines": sum(modules.values())},
        "modules": [_row(m, n) for m, n in modules.items()],
        "big_functions": [],
    }


def _add(path: Path, commit: str, when: datetime, modules: dict[str, int]) -> bool:
    rec = quality_history.record(_doc(commit, when, modules), quality_history.read(path))
    return quality_history.append(path, rec, now=NOW)


def test_record_keeps_only_changed_modules_and_once_per_commit(tmp_path: Path) -> None:
    path = tmp_path / "h.jsonl"
    assert _add(path, "a" * 40, NOW, {"model.board.board": 10, "core.generation.build.runner": 20})
    assert _add(path, "b" * 40, NOW, {"model.board.board": 10, "core.generation.build.runner": 25})
    assert not _add(path, "b" * 40, NOW, {"model.board.board": 99, "core.generation.build.runner": 25})
    records = quality_history.read(path)
    assert [r["commit"][0] for r in records] == ["a", "b"]
    assert set(records[1]["modules"]) == {"core.generation.build.runner"}
    filled = quality_history.filled_modules(records)
    assert filled["model.board.board"]["lines"] == 10
    assert filled["core.generation.build.runner"]["lines"] == 25


def test_big_functions_name_module_complexity_size_and_arguments() -> None:
    funcs = (
        FunctionFacts("small", 5, 4, 2, 1, 0),
        FunctionFacts("tangled", 30, 29, 14, 3, 1),
        FunctionFacts("long", 120, 119, 4, 6, 0),
    )
    facts = [FileFacts(path="model/board/board.py", lines=200, functions=funcs, classes=(), imports=())]
    big = quality_history.big_functions(facts, CLEAN)
    assert [f["name"] for f in big] == ["long", "tangled"]
    assert set(big[0]) == {"module", "name", "complexity", "body_lines", "arguments"}
    assert big[0]["body_lines"] == 119
    assert big[0]["arguments"] == 6


def test_old_history_keeps_one_record_a_day(tmp_path: Path) -> None:
    path = tmp_path / "h.jsonl"
    old_day = NOW - timedelta(days=40)
    _add(path, "1" * 40, old_day.replace(hour=8), {"model.board.board": 10})
    _add(path, "2" * 40, old_day.replace(hour=9), {"model.board.board": 10, "core.new": 5})
    _add(path, "3" * 40, old_day.replace(hour=17), {"model.board.board": 12, "core.new": 5})
    recent = NOW - timedelta(days=2)
    _add(path, "4" * 40, recent.replace(hour=8), {"model.board.board": 13, "core.new": 5})
    _add(path, "5" * 40, recent.replace(hour=9), {"model.board.board": 14, "core.new": 5})
    records = quality_history.read(path)
    assert [r["commit"][0] for r in records] == ["3", "4", "5"]
    assert quality_history.filled_modules(records[:1])["core.new"]["lines"] == 5


def test_module_trend_leaves_out_records_before_the_module_existed(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    path = tmp_path / "h.jsonl"
    _add(path, "a" * 40, NOW - timedelta(days=3), {"model.board.board": 10})
    _add(path, "b" * 40, NOW - timedelta(days=2), {"model.board.board": 10, "core.new": 5})
    _add(path, "c" * 40, NOW - timedelta(days=1), {"model.board.board": 11, "core.new": 7})
    monkeypatch.setattr(quality_cmd, "history_path", lambda: path)
    args = argparse.Namespace(json=False, record=False, history=True, module="core.new")
    assert quality_cmd.quality_command(args) == 0
    lines = capsys.readouterr().out.strip().splitlines()
    assert len(lines) == 2
    assert lines[0].startswith("2026-12-17  bbbbbbbb")
    assert "lines 5" in lines[0]
    assert "lines 7" in lines[1]


def test_the_daily_measure_records_the_files_that_take_the_whole_store(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """The real ``--record`` keeps them: type-only imports count, the store and the entries do not."""
    typed = "from typing import TYPE_CHECKING\nif TYPE_CHECKING:\n    from dev_org.foundation.state.store import Store\n"
    narrow = "from dev_org.foundation.state.store import InMemoryStore\n"
    files = {
        "core/typed.py": typed,
        "core/plain.py": "from dev_org.foundation.state import Store\n",
        "core/narrow.py": narrow,
        "foundation/state/backup.py": typed,
        "service/loop/service.py": typed,
    }
    for name, text in files.items():
        path = tmp_path / "src" / "dev_org" / name
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(text)
    history = tmp_path / "h.jsonl"
    monkeypatch.chdir(tmp_path)
    monkeypatch.setattr(quality_cmd, "history_path", lambda: history)
    monkeypatch.setattr(quality_cmd, "documents_path", lambda: tmp_path / "docs")
    assert quality_cmd.quality_command(argparse.Namespace(record=True)) == 0
    (kept,) = quality_history.read(history)
    assert kept["system"]["whole_store"] == ["core/plain.py", "core/typed.py"]


def test_the_whole_store_is_not_known_when_an_adapter_leaves_the_imports_out() -> None:
    facts = [
        FileFacts(path="core/a.go", lines=1, functions=(), classes=(), imports=("foundation.state.Store",))
    ]
    assert quality_history.whole_store(facts) is None


def test_the_loop_log_and_its_copy_take_only_the_journal_store_never_the_whole_store() -> None:
    """Issue #3946: both read the real tree and name the journal's file store, not ``Store``."""
    root = pathlib.Path(__file__).resolve().parents[7] / "src" / "dev_org"
    paths = [
        root / "core" / "observe" / "log" / "log" / "loop_log.py",
        root / "core" / "observe" / "log" / "log_copy.py",
    ]
    facts = [PythonAdapter().read(root, p) for p in paths]
    assert quality_history.whole_store(facts) == []
    for file in facts:
        assert file.imports is not None
        assert file.type_imports is not None
        names = set(file.imports + file.type_imports)
        assert any(n.endswith(".FileLogStore") for n in names), file.path
        assert not names & quality_history.STORE_NAMES, file.path
