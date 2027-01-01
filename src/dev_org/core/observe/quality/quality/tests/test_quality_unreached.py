"""The quality document counts the source files no entry file reaches (issue #5703, GEN-R42)."""

from __future__ import annotations

import argparse
import json
import subprocess
from typing import TYPE_CHECKING

from dev_org.adapters.agents.quality_python import PythonAdapter
from dev_org.core.observe.quality.quality import measure as quality
from dev_org.core.observe.quality.quality import profile, ratchet, unreached
from dev_org.entries.commands import quality as quality_command
from dev_org.model.contracts.adapter_contracts.language import FileFacts

if TYPE_CHECKING:
    from pathlib import Path

    import pytest

#: cli.py reaches core/used.py at the top and core/late.py inside a function;
#: core/typed.py is only imported for type checking, core/lonely.py by nobody.
TREE = {
    "__init__.py": "",
    "cli.py": (
        "from typing import TYPE_CHECKING\n"
        "from dev_org.core import used\n"
        "if TYPE_CHECKING:\n    from dev_org.core import typed\n"
        "def main():\n    from dev_org.core.late import go\n    return go()\n"
    ),
    "entries/voice/__init__.py": "",
    "entries/voice/plugin.py": (
        "import importlib\nfrom . import helper\n"
        "def engine():\n    return importlib.import_module('dev_org.core.engine')\n"
    ),
    "core/engine.py": "",
    "entries/voice/helper.py": "",
    "core/__init__.py": "",
    "core/used.py": "",
    "core/late.py": "def go():\n    return 1\n",
    "core/typed.py": "",
    "core/lonely.py": "",
    "core/tests/test_lonely.py": "from dev_org.core import lonely\n",
}


def _tree(root: Path, files: dict[str, str] = TREE) -> Path:
    for rel, text in files.items():
        path = root / rel
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(text, encoding="utf-8")
    return root


def _measured(tmp_path: Path) -> dict[str, object]:
    return quality.measure(_tree(tmp_path / "dev_org"), adapter=PythonAdapter())


def test_quality_json_lists_the_files_no_entry_reaches_and_their_number(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    checkout = tmp_path / "checkout"
    _tree(checkout / "src" / "dev_org")
    who = ["-c", "user.name=t", "-c", "user.email=t@t"]
    for step in (["init", "-q"], ["add", "."], [*who, "commit", "-qm", "x"]):
        subprocess.run(["git", *step], cwd=checkout, check=True)
    monkeypatch.setenv("DEVORG_STATE_DIR", str(tmp_path / "state"))
    monkeypatch.setattr("dev_org.core.observe.quality.quality.deliveries.recent", dict)
    monkeypatch.setattr("dev_org.core.observe.quality.quality.delivery_effect.recent", dict)
    monkeypatch.chdir(checkout)
    assert quality_command.quality_command(argparse.Namespace(json=True)) == 0
    found = json.loads(capsys.readouterr().out)[unreached.FIELD]
    assert found == {"count": 2, "files": ["core/lonely.py", "core/typed.py"]}


def test_a_function_import_reaches_a_type_only_import_does_not_and_tests_are_left_out(tmp_path: Path) -> None:
    found = _measured(tmp_path)[unreached.FIELD]
    assert isinstance(found, dict)
    assert "core/late.py" not in found["files"]
    assert "core/engine.py" not in found["files"]
    assert "core/typed.py" in found["files"]
    assert not [f for f in found["files"] if "tests" in f]
    assert found["files"] == ["core/lonely.py", "core/typed.py"]


def test_a_test_file_that_imports_a_lonely_file_does_not_reach_it() -> None:
    files = [
        FileFacts("cli.py", 1, (), (), ()),
        FileFacts("lonely.py", 1, (), (), ()),
        FileFacts("tests/test_lonely.py", 1, (), (), ("lonely",)),
        FileFacts("conftest.py", 1, (), (), ("lonely",)),
    ]
    assert unreached.unreached(files, ("cli.py",)) == {"count": 1, "files": ["lonely.py"]}


def test_the_count_has_no_grade_no_ratchet_and_is_null_when_imports_are_unread(tmp_path: Path) -> None:
    doc = _measured(tmp_path)
    assert unreached.FIELD not in ratchet.RATCHET_MEASURES
    assert unreached.FIELD not in profile.CLEAN.overall
    modules = doc["modules"]
    assert isinstance(modules, list)
    assert all(unreached.FIELD not in row["grades"] for row in modules)
    unread = [FileFacts("cli.py", 1, (), (), ()), FileFacts("a.py", 1, (), (), None)]
    assert unreached.unreached(unread, ("cli.py",)) is None
    assert unreached.unreached([FileFacts("a.py", 1, (), (), ())], ("cli.py",)) is None
