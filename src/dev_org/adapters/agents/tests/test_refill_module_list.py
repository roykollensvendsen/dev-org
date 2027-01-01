"""The refill shows the engine a new project's own modules, or one sentence (issue #4609).

The design note ``docs/design/module-map.md`` is dev-org's own; a new project has
no such note, so the refill used to hand the engine an empty list. The module
list now falls back to the modules a project declares, in the lines ``dev-org
modules`` prints, and to one sentence when none are declared.
"""

from __future__ import annotations

from pathlib import Path
from typing import TYPE_CHECKING

from dev_org.adapters.agents.refill_source import RefillSource
from dev_org.entries.commands import modules as module_map
from dev_org.entries.commands.work import refill_wiring
from dev_org.model.board.board import BoardIssue
from dev_org.model.names.labels import TYPE_EPIC_LABEL

if TYPE_CHECKING:
    import pytest

REPO = Path(__file__).resolve().parents[5]
NOTE = REPO / "docs" / "design" / "module-map.md"


def _module(folder: Path, name: str, uses: list[str] | None = None) -> None:
    """Write one ``module.toml`` declaring ``name`` and its uses."""
    folder.mkdir(parents=True, exist_ok=True)
    (folder / "module.toml").write_text(f'[module]\nname = "{name}"\nuses = {uses or []}\n')


def test_a_python_project_without_the_note_shows_its_declared_modules(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Criterion 1 for Python: the engine sees each module and the ones it may use."""
    _module(tmp_path / "src" / "alpha", "alpha", ["beta"])
    _module(tmp_path / "src" / "beta", "beta", [])
    monkeypatch.chdir(tmp_path)

    found = module_map.read_modules(module_map.modules_root(tmp_path))
    assert refill_wiring.module_map_text() == "\n".join(module_map.graph_lines(found))
    assert refill_wiring.module_map_text() == "MODULES 2\nalpha\n  -> beta [module]\nbeta"


def test_a_rust_project_without_the_note_shows_its_declared_modules(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Criterion 1 for Rust: the crate's own modules are shown, not dev-org's."""
    (tmp_path / "Cargo.toml").write_text('[package]\nname = "sample"\n')
    _module(tmp_path / "src" / "alpha", "alpha", ["beta"])
    _module(tmp_path / "src" / "beta", "beta", [])
    monkeypatch.chdir(tmp_path)

    assert refill_wiring.module_map_text() == "MODULES 2\nalpha\n  -> beta [module]\nbeta"


def test_a_project_with_neither_the_note_nor_modules_gets_one_sentence(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Criterion 2: one sentence says no module list exists, never an empty string."""
    monkeypatch.chdir(tmp_path)
    text = refill_wiring.module_map_text()
    assert "no module list" in text
    assert text != ""


def test_the_drafting_still_runs_when_no_module_list_exists(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Criterion 2: the refill asks the engine with the sentence, and files nothing."""
    monkeypatch.chdir(tmp_path)
    asked: list[str] = []

    def ask(prompt: str) -> str:
        asked.append(prompt)
        return "[]"

    epic = BoardIssue("100", "An epic", labels=frozenset({TYPE_EPIC_LABEL}), body="")
    source = RefillSource(
        ask=ask, module_map=refill_wiring.module_map_text, exists_on_main=lambda _path: False
    )
    drafted = source([epic])
    assert drafted.candidates == ()
    assert "no module list" in asked[0]


def test_dev_orgs_own_repository_is_still_shown_the_design_note(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """Criterion 3: dev-org's own design note is handed to the engine exactly as before."""
    monkeypatch.chdir(REPO)
    assert refill_wiring.module_map_text() == NOTE.read_text(encoding="utf-8")
