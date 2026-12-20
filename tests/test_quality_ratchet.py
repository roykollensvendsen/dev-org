"""The quality ratchet: no module may get worse than on the main it started from (issue #1651).

Acceptance A87 asks that a change which worsens a module is refused, naming
the module and the measure. For each module, ``dev-org quality`` counts its
functions over complexity 10 and 20, its files over 800 lines, its imports
that point up the layers, and whether it sits in an import cycle. This test
measures the checkout and the merge-base with main the same way, with
:func:`dev_org.core.quality.measure`, and fails when any of those numbers
rose. The bar is always the merge-base, so no record file is shared between
branches (the reasoning of ADR-DEV-035); an improvement is the next bar.
"""

from __future__ import annotations

import io
import pathlib
import subprocess
import tarfile

import pytest

from dev_org.agents.quality_python import PythonAdapter
from dev_org.core import quality
from dev_org.core.quality_profile import CLEAN

#: The repository root: the folder above this test file.
ROOT = pathlib.Path(__file__).parent.parent
#: The measured package, relative to the root.
SCOPE = "src/dev_org"
#: The names main may have, tried in order, to find where a branch started.
MAINLINES = ("origin/main", "main")


def _git(root: pathlib.Path, *args: str) -> subprocess.CompletedProcess[bytes]:
    return subprocess.run(["git", *args], cwd=root, capture_output=True, check=False)


def base_of(root: pathlib.Path, mainline: tuple[str, ...] = MAINLINES) -> str | None:
    """The commit on main the branch started from, or None when none is known."""
    for ref in mainline:
        done = _git(root, "merge-base", "HEAD", ref)
        if done.returncode == 0 and done.stdout.strip():
            return done.stdout.decode().strip()
    return None


def moved_modules(root: pathlib.Path, commit: str) -> dict[str, str]:
    """Each module whose file Git sees renamed since ``commit``, to the module the file now sits in."""
    done = _git(root, "diff", "-M", "--name-status", "-z", commit, "--", SCOPE)
    assert done.returncode == 0, done.stderr.decode()
    fields = done.stdout.decode().split("\0")
    moved: dict[str, str] = {}
    at = 0
    while at < len(fields) - 1:
        status = fields[at]
        if status.startswith("R"):
            old, new = (pathlib.Path(f).relative_to(SCOPE) for f in fields[at + 1 : at + 3])
            moved[quality.module_of(old, CLEAN)] = quality.module_of(new, CLEAN)
            at += 3
        else:
            at += 2
    return moved


def measure_at(root: pathlib.Path, commit: str, into: pathlib.Path) -> dict[str, object]:
    """The quality document of ``src/dev_org`` as it was at ``commit``."""
    archive = _git(root, "archive", "--format=tar", commit, SCOPE)
    assert archive.returncode == 0, archive.stderr.decode()
    with tarfile.open(fileobj=io.BytesIO(archive.stdout)) as tar:
        tar.extractall(into, filter="data")
    return quality.measure(into / SCOPE, adapter=PythonAdapter())


def describe(found: list[tuple[str, str, int, int]]) -> str:
    """One line per worsening: the module, the measure, the old and the new value."""
    return "\n".join(f"module {mod}: {name} rose from {old} to {new}" for mod, name, old, new in found)


def check(base: dict[str, object], head: dict[str, object], moved: dict[str, str] | None = None) -> None:
    """Fail when any module's ratchet measure rose from ``base`` to ``head``."""
    found = quality.worsenings(base, head, moved)
    assert not found, "a module got worse than on main:\n" + describe(found)


# --- a seeded repository --------------------------------------------------

COMPLEX = (
    "def f(x):\n" + "".join(f"    if x == {i}:\n        return {i}\n" for i in range(12)) + "    return 0\n"
)
SIMPLE = "def f(x):\n    return x\n"


def _commit(repo: pathlib.Path, files: dict[str, str], message: str) -> None:
    for rel, text in files.items():
        path = repo / SCOPE / rel
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(text, encoding="utf-8")
    _git(repo, "add", "-A")
    assert _git(repo, "commit", "-q", "-m", message).returncode == 0


@pytest.fixture
def repo(tmp_path: pathlib.Path) -> pathlib.Path:
    """A git repository with main holding a simple ``core.a`` and a ``state`` package."""
    repo = tmp_path / "repo"
    repo.mkdir()
    _git(repo, "init", "-q", "-b", "main")
    _git(repo, "config", "user.email", "t@example.com")
    _git(repo, "config", "user.name", "t")
    _commit(repo, {"core/__init__.py": "", "core/a.py": SIMPLE, "state/__init__.py": ""}, "main")
    return repo


def _compare(repo: pathlib.Path, tmp_path: pathlib.Path) -> list[tuple[str, str, int, int]]:
    base = base_of(repo, ("main",))
    assert base
    before = measure_at(repo, base, tmp_path / "base")
    head = quality.measure(repo / SCOPE, adapter=PythonAdapter())
    return quality.worsenings(before, head, moved_modules(repo, base))


def test_a_seeded_worsening_is_refused_naming_module_measure_and_values(
    repo: pathlib.Path, tmp_path: pathlib.Path
) -> None:
    _git(repo, "checkout", "-q", "-b", "worse")
    _commit(repo, {"core/a.py": COMPLEX, "state/__init__.py": "from dev_org.core import a\n"}, "worse")
    found = _compare(repo, tmp_path)
    assert ("core.a", "over_10", 0, 1) in found
    assert ("state", "upward_imports", 0, 1) in found
    with pytest.raises(AssertionError) as refused:
        check(
            measure_at(repo, "main", tmp_path / "main"),
            quality.measure(repo / SCOPE, adapter=PythonAdapter()),
        )
    assert "module core.a: over_10 rose from 0 to 1" in str(refused.value)
    assert "module state: upward_imports rose from 0 to 1" in str(refused.value)


def test_an_import_cycle_is_a_worsening(repo: pathlib.Path, tmp_path: pathlib.Path) -> None:
    _git(repo, "checkout", "-q", "-b", "cycle")
    _commit(
        repo, {"core/a.py": "from dev_org.core import b\n", "core/b.py": "from dev_org.core import a\n"}, "c"
    )
    assert ("core.a", "in_cycle", 0, 1) in _compare(repo, tmp_path)


def test_an_improvement_passes_and_becomes_the_next_bar(repo: pathlib.Path, tmp_path: pathlib.Path) -> None:
    _commit(repo, {"core/a.py": COMPLEX}, "main grows complex")
    _git(repo, "checkout", "-q", "-b", "better")
    _commit(repo, {"core/a.py": SIMPLE, "core/new.py": COMPLEX}, "better, plus a new module")
    assert _compare(repo, tmp_path / "first") == []
    _git(repo, "checkout", "-q", "main")
    _git(repo, "merge", "-q", "--ff-only", "better")
    _git(repo, "checkout", "-q", "-b", "next")
    _commit(repo, {"core/a.py": COMPLEX}, "worse again")
    assert _compare(repo, tmp_path / "second") == [("core.a", "over_10", 0, 1)]


def test_files_moved_into_a_folder_bring_their_bar_with_them(
    repo: pathlib.Path, tmp_path: pathlib.Path
) -> None:
    """Moving ``core/a.py`` and ``core/a_rate.py`` into ``core/a/`` changes no code (PR #2038)."""
    _commit(repo, {"core/a.py": COMPLEX, "core/a_rate.py": COMPLEX}, "main holds two complex modules")
    _git(repo, "checkout", "-q", "-b", "folder")
    (repo / SCOPE / "core/a").mkdir()
    _git(repo, "mv", f"{SCOPE}/core/a.py", f"{SCOPE}/core/a/events.py")
    _git(repo, "mv", f"{SCOPE}/core/a_rate.py", f"{SCOPE}/core/a/rate.py")
    _commit(repo, {"core/a/__init__.py": ""}, "give the module a folder")
    assert _compare(repo, tmp_path / "moved") == []
    _commit(repo, {"core/a/hourly.py": COMPLEX}, "and a new complex file inside it")
    assert _compare(repo, tmp_path / "grown") == [("core.a", "over_10", 2, 3)]


# --- the real checkout ----------------------------------------------------


def test_no_module_is_worse_than_on_the_main_it_started_from(tmp_path: pathlib.Path) -> None:
    """The guard on this repository: CI runs it in the normal suite (acceptance A87)."""
    base = base_of(ROOT)
    if base is None:
        pytest.skip("no main to find the branch's base; fetch main to run the quality ratchet")
    head = quality.measure(ROOT / SCOPE, adapter=PythonAdapter())
    check(measure_at(ROOT, base, tmp_path), head, moved_modules(ROOT, base))
