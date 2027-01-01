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
import os
import pathlib
import subprocess

from dev_org.entries.commands.check import CONTRACT_GATE

ROOT = pathlib.Path(__file__).resolve().parents[1]

#: Files that made a bare folder before this check; the list may only shrink.
KNOWN = frozenset(
    {
        "src/dev_org/core/merge/steps/merge/tests/test_merge_conflicts.py",
        "src/dev_org/service/loop/loop_wiring/kept_partial.py",
        "src/dev_org/adapters/machines/providers/jobs.py",
        "tests/test_a77_rest_mcp_equivalence.py",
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


#: A shell command that removes what it made: a ``rm -rf`` or a ``trap``.
_SHELL_REMOVALS = ("rm -rf", "trap ")


def shell_leaves_folders(text: str) -> bool:
    """Whether this text runs ``mktemp -d`` in a command and never removes a folder.

    The guard above reads Python calls only, so a ``mktemp -d`` inside a
    command string slipped past it, and the contract gate left one copy of
    main in ``/tmp`` per run (issue #4703).
    """
    return "mktemp -d" in text and not any(removal in text for removal in _SHELL_REMOVALS)


def _shell_offenders() -> set[str]:
    found: set[str] = set()
    for top in ("src", "scripts"):
        for path in (ROOT / top).rglob("*"):
            if path.suffix in {".py", ".sh"} and shell_leaves_folders(path.read_text(encoding="utf-8")):
                found.add(path.relative_to(ROOT).as_posix())
    return found


def test_no_command_string_makes_a_temporary_folder_it_never_removes() -> None:
    """A ``mktemp -d`` under ``src/`` or ``scripts/`` needs a ``rm -rf`` or a ``trap``."""
    assert _shell_offenders() == set(), "remove the folder with rm -rf or a trap"


def test_the_shell_rule_tells_a_kept_folder_from_a_removed_one() -> None:
    """The rule itself: a bare ``mktemp -d`` is refused, one with a removal passes."""
    bare = 'GATE = "base=$(mktemp -d) && tar -x -C $base"\n'
    assert shell_leaves_folders(bare)
    assert not shell_leaves_folders(bare + "trap 'rm -rf $base' EXIT\n")
    assert not shell_leaves_folders('work="$(mktemp -d)"\nrm -rf "$work"\n')


def _repo_with_main(root: pathlib.Path) -> None:
    """A small git repository whose ``origin/main`` holds one source file."""
    (root / "src").mkdir(parents=True)
    (root / "src" / "a.py").write_text("x = 1\n", encoding="utf-8")
    git = ["git", "-c", "user.name=t", "-c", "user.email=t@example.com"]
    for command in (["init", "-q"], ["add", "src"], ["commit", "-q", "-m", "a"]):
        subprocess.run([*git, *command], cwd=root, check=True)
    subprocess.run(["git", "update-ref", "refs/remotes/origin/main", "HEAD"], cwd=root, check=True)


def _stand_in_uv(bin_dir: pathlib.Path, code: int) -> None:
    """A ``uv`` that reads the changed files and exits with ``code``, as the contract check would."""
    bin_dir.mkdir(exist_ok=True)
    uv = bin_dir / "uv"
    uv.write_text(f"#!/bin/sh\ncat >/dev/null\nexit {code}\n", encoding="utf-8")
    uv.chmod(0o755)


def _run_gate(repo: pathlib.Path, temp: pathlib.Path, bin_dir: pathlib.Path) -> int:
    env = {**os.environ, "TMPDIR": str(temp), "PATH": f"{bin_dir}{os.pathsep}{os.environ['PATH']}"}
    gate = subprocess.run(["sh", "-c", CONTRACT_GATE], cwd=repo, env=env, check=False)
    return gate.returncode


def test_the_contract_gate_leaves_no_folder_behind_when_it_passes_or_fails(
    tmp_path: pathlib.Path,
) -> None:
    """Run the gate twice, once passing and once failing: the temporary folder stays empty."""
    repo, temp, bin_dir = tmp_path / "repo", tmp_path / "tmp", tmp_path / "bin"
    temp.mkdir()
    _repo_with_main(repo)
    _stand_in_uv(bin_dir, 0)
    assert _run_gate(repo, temp, bin_dir) == 0
    _stand_in_uv(bin_dir, 1)
    assert _run_gate(repo, temp, bin_dir) == 1
    assert list(temp.iterdir()) == []
