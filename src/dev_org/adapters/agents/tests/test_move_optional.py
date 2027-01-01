"""rope stays optional: projects without it still run, and the mover says so (issue #3718).

These tests live apart from ``src/dev_org/adapters/agents/tests/test_move.py``, which skips itself when
rope is missing, so they run whether or not the move extra is installed.
"""

from __future__ import annotations

import importlib
import tomllib
from pathlib import Path
from typing import TYPE_CHECKING

from dev_org.adapters.agents.move.python import PythonMover
from dev_org.model.contracts.adapter_contracts.move import NO_MOVER

if TYPE_CHECKING:
    from types import ModuleType

    import pytest

_ROOT = Path(__file__).resolve().parents[5]


def _project() -> dict[str, object]:
    with (_ROOT / "pyproject.toml").open("rb") as handle:
        project: dict[str, object] = tomllib.load(handle)["project"]
    return project


def test_rope_is_an_optional_extra_and_never_a_main_dependency() -> None:
    project = _project()
    main = project["dependencies"]
    extras = project["optional-dependencies"]
    assert isinstance(main, list)
    assert isinstance(extras, dict)
    assert not [dep for dep in main if dep.startswith("rope")]
    assert [dep for dep in extras["move"] if dep.startswith("rope")]


def test_without_rope_the_python_mover_changes_nothing_and_says_why(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    real = importlib.import_module

    def no_rope(name: str, package: str | None = None) -> ModuleType:
        if name.startswith("rope"):
            raise ImportError(name)
        return real(name, package)

    monkeypatch.setattr(importlib, "import_module", no_rope)
    source = tmp_path / "a.py"
    source.write_text("def helper():\n    return 1\n")
    result = PythonMover().move(tmp_path, "a.py", "helper", "b.py")
    assert result.status == NO_MOVER
    assert "move extra" in result.reason
    assert result.changed == ()
    assert source.read_text() == "def helper():\n    return 1\n"
    assert not (tmp_path / "b.py").exists()
