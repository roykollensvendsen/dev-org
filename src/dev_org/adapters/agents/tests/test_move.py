"""The move step: ``dev-org move`` moves a symbol and rewrites its imports (issue #3718)."""

from __future__ import annotations

import subprocess
import sys
from pathlib import Path

import pytest

from dev_org import cli
from dev_org.adapters.agents.move.python import PythonMover, definition_offset
from dev_org.adapters.agents.quality_rust import RustAdapter
from dev_org.model.contracts.adapter_contracts.move import MISSING, NO_MOVER
from dev_org.service.journal import quality_reading
from dev_org.service.loop import cli_errors

pytest.importorskip("rope")


def _package(root: Path) -> None:
    """A tiny package: ``helper`` lives in ``pkg/a.py`` and ``pkg/c.py`` calls it."""
    pkg = root / "pkg"
    pkg.mkdir()
    (pkg / "__init__.py").write_text("")
    (pkg / "a.py").write_text("def helper():\n    return 42\n\n\ndef other():\n    return 1\n")
    (pkg / "b.py").write_text('"""The target module."""\n')
    (pkg / "c.py").write_text("from pkg.a import helper\n\n\ndef use():\n    return helper()\n")


def test_dev_org_move_rewrites_the_callers_import(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    _package(tmp_path)
    monkeypatch.chdir(tmp_path)
    assert cli.main(["move", "pkg/a.py", "helper", "pkg/b.py"]) == 0
    out = capsys.readouterr().out
    assert "pkg/c.py" in out
    assert "pkg/b.py" in out
    assert "helper" in (tmp_path / "pkg" / "b.py").read_text()
    assert "def helper" not in (tmp_path / "pkg" / "a.py").read_text()
    caller = (tmp_path / "pkg" / "c.py").read_text()
    assert "pkg.b" in caller
    assert "pkg.a" not in caller
    check = "import pkg.c; assert pkg.c.use() == 42"
    run = subprocess.run(
        [sys.executable, "-c", check], cwd=tmp_path, capture_output=True, text=True, check=False
    )
    assert run.returncode == 0, run.stderr


def test_dev_org_move_refuses_without_all_three_arguments() -> None:
    assert cli.main(["move", "pkg/a.py"]) == cli_errors.Exit.USAGE


def test_dev_org_move_changes_nothing_when_the_name_is_missing(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    _package(tmp_path)
    before = {p.name: p.read_text() for p in (tmp_path / "pkg").iterdir()}
    monkeypatch.chdir(tmp_path)
    assert cli.main(["move", "pkg/a.py", "absent", "pkg/b.py"]) == 1
    assert MISSING in capsys.readouterr().out
    assert {p.name: p.read_text() for p in (tmp_path / "pkg").iterdir()} == before


def test_dev_org_move_says_rust_has_no_mover(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    (tmp_path / "Cargo.toml").write_text('[package]\nname = "c"\n')
    (tmp_path / "src").mkdir()
    (tmp_path / "src" / "lib.rs").write_text("pub fn helper() {}\n")
    monkeypatch.chdir(tmp_path)
    assert cli.main(["move", "src/lib.rs", "helper", "src/other.rs"]) == 1
    assert NO_MOVER in capsys.readouterr().out
    assert not (tmp_path / "src" / "other.rs").exists()


def test_the_mover_follows_the_checkouts_language(tmp_path: Path) -> None:
    assert isinstance(quality_reading.mover_for(tmp_path), PythonMover)
    (tmp_path / "Cargo.toml").write_text("")
    mover = quality_reading.mover_for(tmp_path)
    assert isinstance(mover, RustAdapter)
    assert mover.move(tmp_path, "src/lib.rs", "x", "src/y.rs").status == NO_MOVER


def test_definition_offset_finds_functions_classes_and_variables() -> None:
    text = "import os\n\nLIMIT: int = 3\n\n\nclass Box:\n    pass\n\n\nasync def run():\n    pass\n"
    assert text[definition_offset(text, "LIMIT") or 0 :].startswith("LIMIT")
    assert text[definition_offset(text, "Box") or 0 :].startswith("Box")
    assert text[definition_offset(text, "run") or 0 :].startswith("run")
    assert definition_offset(text, "os") is None


def test_the_architecture_skill_sends_engines_to_dev_org_move_first() -> None:
    skill = Path(__file__).resolve().parents[5] / "skills" / "dev-org-architecture" / "SKILL.md"
    text = skill.read_text(encoding="utf-8")
    assert "try `dev-org move SOURCE NAME TARGET` first" in text
    assert "Edit by hand only what the tool cannot do" in text
