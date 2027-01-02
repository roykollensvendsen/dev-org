"""``dev-org tests owners`` names the module that owns each test file (issue #5759)."""

from __future__ import annotations

import json
from pathlib import Path
from typing import TYPE_CHECKING

from dev_org import cli
from dev_org.core.plan.modules import maintainers
from dev_org.entries.commands import tests_owners

if TYPE_CHECKING:
    import pytest


def _write(root: Path, relative: str, text: str) -> None:
    path = root / relative
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(text, encoding="utf-8")


def _fake_tree(root: Path) -> None:
    """Two declared modules and three test files: one owned, one shared, one with no owner."""
    _write(root, "src/dev_org/alpha/module.toml", '[module]\nname = "dev_org.alpha"\n')
    _write(root, "src/dev_org/beta/module.toml", '[module]\nname = "dev_org.beta"\n')
    _write(root, "tests/test_only_alpha.py", "from dev_org.alpha import one\n")
    _write(
        root,
        "tests/test_mostly_beta.py",
        "from dev_org.alpha import one\nfrom dev_org.beta import two, three\n",
    )
    _write(root, "tests/test_nothing.py", "import json\nfrom dev_org import cli\n")


def test_a_fake_tree_gives_each_test_file_its_expected_owner(tmp_path: Path) -> None:
    _fake_tree(tmp_path)
    found = tests_owners.report(tmp_path)
    owners = {entry["path"]: (entry["owner"], entry["shared"]) for entry in found["files"]}
    assert owners == {
        "tests/test_mostly_beta.py": ("dev_org.beta", True),
        "tests/test_nothing.py": ("none", False),
        "tests/test_only_alpha.py": ("dev_org.alpha", False),
    }
    assert found["modules"] == [
        {"module": "dev_org.alpha", "files": 1, "shared": 0},
        {"module": "dev_org.beta", "files": 1, "shared": 1},
    ]
    assert found["unowned"] == 1


def test_a_tie_goes_to_the_module_name_that_sorts_first(tmp_path: Path) -> None:
    _fake_tree(tmp_path)
    _write(tmp_path, "tests/test_tie.py", "from dev_org.beta import two\nfrom dev_org.alpha import one\n")
    owners = {entry["path"]: entry["owner"] for entry in tests_owners.report(tmp_path)["files"]}
    assert owners["tests/test_tie.py"] == "dev_org.alpha"


def test_the_command_prints_every_test_file_with_its_owner_as_json(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    _fake_tree(tmp_path)
    monkeypatch.setattr(maintainers, "default_root", lambda: tmp_path)
    assert cli.main(["tests", "owners", "--json"]) == 0
    printed = json.loads(capsys.readouterr().out)
    assert printed["schema"] == "dev-org.test-owners.v1"
    assert {entry["path"]: entry["owner"] for entry in printed["files"]}["tests/test_nothing.py"] == "none"
    assert {module["module"]: module["shared"] for module in printed["modules"]} == {
        "dev_org.alpha": 0,
        "dev_org.beta": 1,
    }


def test_the_command_counts_each_module_s_files_for_a_person(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    _fake_tree(tmp_path)
    monkeypatch.setattr(maintainers, "default_root", lambda: tmp_path)
    assert cli.main(["tests", "owners"]) == 0
    assert capsys.readouterr().out.splitlines() == [
        "TEST FILES 3",
        "dev_org.alpha: 1 files, 0 shared",
        "dev_org.beta: 1 files, 1 shared",
        "none: 1 files",
    ]


def test_no_shared_test_file_is_owned_by_the_stall_watch_alone() -> None:
    """The stall watch's own tests live in its folder, not in ``tests/`` (MOD-R1, issue #6139)."""
    files = tests_owners.report(Path(__file__).resolve().parents[1])["files"]
    alone = [
        entry["path"]
        for entry in files
        if entry["owner"] == "dev_org.core.observe.watch.stall" and not entry["shared"]
    ]
    assert alone == []


def test_the_scenario_comparison_tests_are_no_longer_in_the_shared_folder() -> None:
    """They live beside the generation code, not in ``tests/`` (MOD-R1, issue #6757)."""
    root = Path(__file__).resolve().parents[1]
    paths = {entry["path"] for entry in tests_owners.report(root)["files"]}
    moved = {f"tests/test_scenario_{name}.py" for name in ("compare", "compare_kept", "history")}
    assert paths.isdisjoint(moved)
    module_tests = root / "src/dev_org/core/generation/tests"
    assert all((module_tests / Path(path).name).is_file() for path in moved)
