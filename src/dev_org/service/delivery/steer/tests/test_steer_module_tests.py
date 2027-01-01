"""A change to steering runs only the tests it can affect, and the list stays complete (issue #3054).

Steering means sending a message to a running engine session. Its folder names
its tests in ``module.toml``; the commands that use the folder are no declared
modules, so their tests stand in the same list. That list is written in
``module.toml`` only: these tests read it from there and keep no copy, so a new
test that imports steering is added in one place (issue #6477).
"""

from __future__ import annotations

import ast
from pathlib import Path

from tests.test_architecture import _dev_org_targets, _within

from dev_org.core.delivery.checks.module_tests import classify, read_modules

ROOT = Path(__file__).resolve().parents[6]
STEER = "dev_org.service.delivery.steer"
STEER_FILE = "src/dev_org/service/delivery/steer/__init__.py"
#: The folder's own tests folder, which holds this file.
OWN_TESTS = Path(__file__).parent.relative_to(ROOT).as_posix()


def _named_tests() -> set[str]:
    (module,) = [module for module in read_modules(ROOT) if module.name == STEER]
    return set(module.tests)


def _copied(source: str, named: set[str]) -> set[str]:
    """Each entry of ``named`` that ``source`` writes out as a literal string."""
    strings = {node.value for node in ast.walk(ast.parse(source)) if isinstance(node, ast.Constant)}
    return named & strings


def _unnamed(root: Path, named: set[str]) -> list[str]:
    """Each test file below ``root`` that imports the steering folder and is not in ``named``."""
    files = [*(root / "tests").rglob("test_*.py"), *(root / "src").rglob("test_*.py")]
    importing = {
        file.relative_to(root).as_posix()
        for file in files
        if any(_within(target, STEER) for target in _dev_org_targets(file))
    }
    # A named folder, such as the module's own tests folder, names each test inside it.
    return sorted(file for file in importing - named if not any(file.startswith(f"{n}/") for n in named))


def test_a_steer_change_runs_only_the_named_tests() -> None:
    result = classify([STEER_FILE], "pull_request", read_modules(ROOT))
    assert result["code"] == "false", "the whole suite would run"
    assert result["folders"] == "src/dev_org/service/delivery/steer"
    named = _named_tests()
    assert OWN_TESTS in named
    assert set(result["tests"].split()) == named


def test_the_list_of_tests_is_not_copied_into_this_file() -> None:
    """A second, hand-typed copy made two lists clash on every merge (PR #6476)."""
    named = _named_tests()
    copied = _copied(Path(__file__).read_text(encoding="utf-8"), named)
    assert copied == set(), (
        f"read these from src/dev_org/service/delivery/steer/module.toml instead: {sorted(copied)}"
    )
    # A copy written as a set of strings is seen.
    entry = min(named)
    assert _copied(f"TESTS = {{{entry!r}}}\n", named) == {entry}


def test_the_copy_that_clashed_in_pr_6476_is_seen() -> None:
    """The hand-typed set of issue #6482, with the folder's own tests apart, is refused entry by entry."""
    named = _named_tests()
    others = sorted(named - {OWN_TESTS})
    lines = "".join(f"    {entry!r},\n" for entry in others)
    source = f"OWN_TESTS = {{{OWN_TESTS!r}}}\nCOMMAND_TESTS: set[str] = {{\n{lines}}}\n"
    assert _copied(source, named) == named
    assert _copied(source, named - {OWN_TESTS}) == set(others)


def test_a_change_to_the_guide_alone_runs_the_guide_test() -> None:
    result = classify(["src/dev_org/service/delivery/steer/AGENTS.md"], "pull_request", read_modules(ROOT))
    assert result["code"] == "false", "the whole suite would run"
    assert OWN_TESTS in result["tests"].split()


def test_every_test_that_imports_steer_is_named() -> None:
    named = _named_tests()
    missing = _unnamed(ROOT, named)
    assert missing == [], f"add to the tests in src/dev_org/service/delivery/steer/module.toml: {missing}"
    # Taken off the list, a test outside the folder that imports it is reported by its name.
    outside = min(test for test in named if test.endswith(".py"))
    assert _unnamed(ROOT, named - {outside}) == [outside]


def test_each_way_to_import_steer_is_seen(tmp_path: Path) -> None:
    samples = {
        "tests/test_whole.py": "from dev_org.service.delivery import attempts, steer\n",
        "tests/test_name.py": "from dev_org.service.delivery.steer import _can_steer\n",
        "tests/deep/test_inside.py": "def test_x():\n    import dev_org.service.delivery.steer\n",
        "src/dev_org/entries/tui/tests/test_view.py": "from dev_org.service.delivery import steer as s\n",
        "tests/test_command.py": "from dev_org.entries.commands import steer\n",
    }
    for name, text in samples.items():
        (tmp_path / name).parent.mkdir(parents=True, exist_ok=True)
        (tmp_path / name).write_text(text)
    assert _unnamed(tmp_path, set()) == sorted(set(samples) - {"tests/test_command.py"})
