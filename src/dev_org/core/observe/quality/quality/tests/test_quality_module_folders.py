"""How much each module's folder holds of its own, in the quality document and its printed lines (issue #5856)."""

from __future__ import annotations

import argparse
import json
from typing import TYPE_CHECKING, Any

import pytest

from dev_org.core.observe.quality.quality import deliveries as quality_deliveries
from dev_org.core.observe.quality.quality import module_folders
from dev_org.entries.commands import quality as quality_cmd

if TYPE_CHECKING:
    from pathlib import Path

#: A small checkout: one module holds everything of its own, the other only its agent file.
CHECKOUT = {
    "pyproject.toml": '[project]\nname = "trial"\n',
    "src/dev_org/__init__.py": "",
    "src/dev_org/lane/module.toml": '[module]\nname = "dev_org.lane"\n',
    "src/dev_org/lane/__init__.py": "",
    "src/dev_org/lane/open.py": "def open(a):\n    return a\n",
    "src/dev_org/lane/AGENTS.md": "# Lane\n",
    "src/dev_org/lane/SPEC.md": "# Lane rules\n",
    "src/dev_org/lane/docs/how.md": "# How\n",
    "src/dev_org/lane/tests/__init__.py": "",
    "src/dev_org/lane/tests/test_open.py": "def test_open():\n    pass\n",
    "src/dev_org/gate/module.toml": '[module]\nname = "dev_org.gate"\n',
    "src/dev_org/gate/__init__.py": "",
    "src/dev_org/gate/AGENTS.md": "# Gate\n",
    "tests/test_gate.py": "def test_gate():\n    pass\n",
    "tests/test_more.py": "def test_more():\n    pass\n",
    "tests/helper.py": "",
}


def _tree(root: Path, files: dict[str, str]) -> Path:
    for rel, text in files.items():
        (root / rel).parent.mkdir(parents=True, exist_ok=True)
        (root / rel).write_text(text, encoding="utf-8")
    return root


def test_each_module_says_what_its_folder_holds_with_totals_and_the_tests_share(tmp_path: Path) -> None:
    part = module_folders.measure(_tree(tmp_path, CHECKOUT))
    rows = {row["module"]: row for row in part["modules"]}
    assert rows["dev_org.lane"] == {
        "module": "dev_org.lane",
        "folder": "src/dev_org/lane",
        "tests": True,
        "rules": True,
        "docs": True,
        "agents": True,
    }
    gate = rows["dev_org.gate"]
    assert (gate["tests"], gate["rules"], gate["docs"], gate["agents"]) == (False, False, False, True)
    assert part["totals"] == {"modules": 2, "tests": 1, "rules": 1, "docs": 1, "agents": 2}
    assert (part["test_files"], part["in_module_folders"], part["share"]) == (3, 1, 33.3)


def test_a_test_file_in_a_module_folder_but_not_its_tests_folder_still_counts_in_the_share() -> None:
    paths = ["src/a/module.toml", "src/a/test_near.py", "tests/test_far.py", "src/b/tests/test_lost.py"]
    part = module_folders.measure_paths(paths)
    assert part["modules"][0]["tests"] is False
    assert (part["test_files"], part["in_module_folders"], part["share"]) == (3, 1, 33.3)
    assert module_folders.measure_paths([])["share"] is None


def test_the_totals_fit_one_line() -> None:
    part = module_folders.measure_paths(["src/a/module.toml", "src/a/AGENTS.md", "src/a/tests/test_x.py"])
    line = module_folders.totals_line(part)
    assert "\n" not in line
    assert line == (
        "module folders: 1/1 hold their tests, 0 their rules, 0 their docs, 1 their agent file;"
        " test files inside module folders: 1 of 1 (100.0%)"
    )
    assert module_folders.totals_line(None) == "module folders: not measured"


def _run(monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str], root: Path, **args: Any) -> str:
    monkeypatch.setattr(quality_deliveries, "recent", dict)
    monkeypatch.chdir(root)
    assert quality_cmd.quality_command(argparse.Namespace(**args)) == 0
    return capsys.readouterr().out


def test_dev_org_quality_json_holds_the_module_folders_part(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    doc = json.loads(_run(monkeypatch, capsys, _tree(tmp_path, CHECKOUT), json=True))
    part = doc["module_folders"]
    assert part["totals"]["modules"] == 2
    assert {row["module"] for row in part["modules"]} == {"dev_org.lane", "dev_org.gate"}
    assert part["share"] == 33.3


def test_dev_org_quality_prints_the_module_folders_totals(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    out = _run(monkeypatch, capsys, _tree(tmp_path, CHECKOUT)).splitlines()
    assert (
        "module folders: 1/2 hold their tests, 1 their rules, 1 their docs, 2 their agent file;"
        in "\n".join(out)
    )
    assert any(line.endswith("test files inside module folders: 1 of 3 (33.3%)") for line in out)


def test_dev_org_quality_leaves_tests_of_the_test_setup_out_of_the_share(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    """A test that imports only the suite's helpers belongs to no module (issue #6967)."""
    setup = {
        "tests/test_helper.py": "import json\n\nimport helper\nimport pytest\n",
        "tests/test_helper_by_package.py": "from tests import helper\n",
    }
    counted = {
        "tests/test_gate.py": "import helper\nfrom dev_org import gate\n",
        "tests/test_more.py": "def test_more():\n    import helper\n    import dev_org.lane\n",
    }
    root = _tree(tmp_path, CHECKOUT | setup | counted)
    share = module_folders.tests_share(module_folders.checkout_paths(root), module_folders.reader(root))
    assert share == {"test_files": 3, "in_module_folders": 1, "share": 33.3}
    out = _run(monkeypatch, capsys, root).splitlines()
    assert any(line.endswith("test files inside module folders: 1 of 3 (33.3%)") for line in out)


@pytest.mark.parametrize(
    "source",
    [
        "import json\n",  # no helper of the suite
        "import helper\nimport changelog\n",  # tests a script too
        "import test_gate\n",  # another test is no helper
        "import helper\ndef (\n",  # cannot be read
    ],
)
def test_a_shared_test_of_anything_but_the_setup_still_counts(source: str) -> None:
    paths = ["tests/helper.py", "tests/test_gate.py", "tests/test_x.py"]
    sources = {"tests/test_gate.py": "", "tests/test_x.py": source}
    assert module_folders.setup_tests(paths, sources.__getitem__) == set()
