"""Every test that starts pytest in a child process strips the parent's options (issue #2067).

On 20 December main turned red twice from one race: a child pytest inherited
CI's ``-n auto --cov`` and crashed on a coverage file the outer run's workers
were writing. ``tests/_nested_run.py`` drops those options, through
``child_pytest`` or ``plain_env``. This test fails a file under ``tests/`` or
a module's own ``tests/`` that starts pytest itself without calling either.
"""

from __future__ import annotations

import ast
import itertools
import pathlib

ROOT = pathlib.Path(__file__).resolve().parent.parent
FOLDERS = (ROOT / "tests", *sorted((ROOT / "src" / "dev_org").rglob("tests")))
#: The helpers that hand a child pytest an environment without the parent's options.
HELPERS = {"child_pytest", "plain_env"}
#: Files whose child pytest is meant to run with coverage, by name. Each says why in a comment.
WITH_COVERAGE: frozenset[str] = frozenset()
#: The helper's own module builds the command it guards.
OWN_MODULE = "tests/_nested_run.py"


def _text(node: ast.AST) -> str | None:
    return node.value if isinstance(node, ast.Constant) and isinstance(node.value, str) else None


def _starts_pytest(tree: ast.AST) -> bool:
    """Whether the source builds a command that runs pytest: ``-m pytest``, or ``pytest`` first."""
    for node in ast.walk(tree):
        if isinstance(node, (ast.List, ast.Tuple)):
            words = [_text(e) for e in node.elts]
            if any(a == "-m" and b == "pytest" for a, b in itertools.pairwise(words)):
                return True
        if isinstance(node, ast.Call) and _is_subprocess(node.func) and node.args:
            first = node.args[0]
            if isinstance(first, (ast.List, ast.Tuple)) and first.elts and _text(first.elts[0]) == "pytest":
                return True
    return False


def _is_subprocess(func: ast.expr) -> bool:
    owner = func.value if isinstance(func, ast.Attribute) else None
    return isinstance(owner, ast.Name) and owner.id == "subprocess"


def _called_name(func: ast.expr) -> str:
    if isinstance(func, ast.Name):
        return func.id
    return func.attr if isinstance(func, ast.Attribute) else ""


def _calls_a_helper(tree: ast.AST) -> bool:
    calls = (node for node in ast.walk(tree) if isinstance(node, ast.Call))
    return any(_called_name(call.func) in HELPERS for call in calls)


def bypassing(source: str) -> bool:
    """Whether this source starts a child pytest without the shared helper."""
    tree = ast.parse(source)
    return _starts_pytest(tree) and not _calls_a_helper(tree)


def test_every_child_pytest_goes_through_the_helper() -> None:
    offenders = []
    for folder in FOLDERS:
        for path in sorted(folder.rglob("*.py")):
            name = path.relative_to(ROOT).as_posix()
            if name == OWN_MODULE or name in WITH_COVERAGE:
                continue
            if bypassing(path.read_text(encoding="utf-8")):
                offenders.append(name)
    assert not offenders, (
        "these start pytest in a child process without child_pytest or plain_env "
        f"from tests/_nested_run.py: {offenders}"
    )


def test_a_child_pytest_without_the_helper_is_caught() -> None:
    bare = "import subprocess, sys\nsubprocess.run([sys.executable, '-m', 'pytest', '-q'])\n"
    first = "import subprocess\nsubprocess.run(['pytest', '-q'], check=False)\n"
    helped = (
        "import subprocess, sys\nfrom _nested_run import plain_env\n"
        "subprocess.run([sys.executable, '-m', 'pytest'], env=plain_env())\n"
    )
    assert bypassing(bare)
    assert bypassing(first)
    assert not bypassing(helped)
    assert not bypassing("argv = ('pytest',)\n")


def test_the_coverage_list_names_files_that_exist() -> None:
    assert all((ROOT / name).is_file() for name in WITH_COVERAGE)
