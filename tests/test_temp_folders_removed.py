"""No new code makes a temporary folder it never removes (issue #4644).

On 26.12 the rig's ``/tmp``, which lives in memory, ran out of file slots:
about 34,000 leftover folders, several from dev-org's own code and tests,
which called ``tempfile.mkdtemp`` and never removed the folder. A file under
``src/`` or ``tests/`` that calls it must also remove what it made
(``shutil.rmtree`` or a ``cleanup``); better still, it uses pytest's
``tmp_path`` or a ``tempfile.TemporaryDirectory``.
"""

from __future__ import annotations

import ast
import pathlib

ROOT = pathlib.Path(__file__).resolve().parents[1]

#: Files that made a bare folder before this check; the list may only shrink.
KNOWN = frozenset(
    {
        "src/dev_org/loop_wiring/kept_partial.py",
        "src/dev_org/providers/jobs.py",
        "tests/test_a77_rest_mcp_equivalence.py",
        "tests/test_merge_conflicts.py",
        "tests/test_remote_dispatch.py",
    }
)

_REMOVALS = ("rmtree", "cleanup")


def _called_names(tree: ast.AST) -> set[str]:
    """Every function or method name the module calls."""
    names: set[str] = set()
    for node in ast.walk(tree):
        if not isinstance(node, ast.Call):
            continue
        func = node.func
        if isinstance(func, ast.Attribute):
            names.add(func.attr)
        elif isinstance(func, ast.Name):
            names.add(func.id)
    return names


def leaves_folders(source: str) -> bool:
    """Whether this module makes a temporary folder and never removes one."""
    called = _called_names(ast.parse(source))
    return "mkdtemp" in called and not called.intersection(_REMOVALS)


def _offenders() -> set[str]:
    found: set[str] = set()
    for top in ("src", "tests"):
        for path in (ROOT / top).rglob("*.py"):
            if leaves_folders(path.read_text(encoding="utf-8")):
                found.add(path.relative_to(ROOT).as_posix())
    return found


def test_no_new_file_makes_a_temporary_folder_it_never_removes() -> None:
    """A bare ``mkdtemp`` with no removal fails, outside the shrinking list."""
    offenders = _offenders()
    assert offenders <= KNOWN, f"remove the folder, or use tmp_path: {sorted(offenders - KNOWN)}"
    assert offenders >= KNOWN, f"fixed, so drop from KNOWN: {sorted(KNOWN - offenders)}"


def test_the_check_tells_a_kept_folder_from_a_removed_one() -> None:
    """The rule itself: a bare call is refused, one with a removal passes."""
    bare = "import tempfile\nfolder = tempfile.mkdtemp()\n"
    removed = bare + "import shutil\nshutil.rmtree(folder)\n"
    held = "import tempfile\nwith tempfile.TemporaryDirectory() as folder:\n    pass\n"
    assert leaves_folders(bare)
    assert not leaves_folders(removed)
    assert not leaves_folders(held)
