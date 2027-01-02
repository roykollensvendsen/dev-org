"""The share of test files inside module folders may not fall below main's (issue #5856, epic #5765).

Epic #5765 moves each module's tests out of the shared ``tests/`` folder and
into the module's own folder. A change that lands a new test in the shared
folder, or moves one back, lowers the share; this guard refuses it. The bar is
the merge-base with main, as for the other ratchets, so no record file is
shared between branches.
"""

from __future__ import annotations

import subprocess
from typing import TYPE_CHECKING

import pytest

from dev_org.core.observe.quality.quality import module_folders
from dev_org.core.observe.quality.quality.tests.test_quality_ratchet import ROOT, base_of

if TYPE_CHECKING:
    import pathlib
    from collections.abc import Sequence

#: A module with one test in its folder, and one test in the shared folder.
MAIN = ["src/dev_org/a/module.toml", "src/dev_org/a/tests/test_a.py", "tests/test_shared.py"]


def paths_at(root: pathlib.Path, commit: str) -> list[str]:
    """Every file Git holds at ``commit`` under the folders the share is counted in."""
    done = subprocess.run(
        ["git", "ls-tree", "-r", "--name-only", commit, "--", *module_folders.SEARCHED],
        cwd=root,
        capture_output=True,
        check=True,
    )
    return done.stdout.decode().splitlines()


def refusal(base: Sequence[str], head: Sequence[str]) -> str | None:
    """Why ``head`` is refused against ``base``: its share of tests in module folders fell; None if not."""
    was, now = module_folders.tests_share(base), module_folders.tests_share(head)
    if was["share"] is None or now["share"] is None or now["share"] >= was["share"]:
        return None
    return (
        f"the share of test files inside module folders fell from {was['share']}% to {now['share']}%"
        f" ({now['in_module_folders']} of {now['test_files']}); put a new test in its module's tests/ folder"
    )


def _commit(repo: pathlib.Path, files: Sequence[str]) -> str:
    for rel in files:
        (repo / rel).parent.mkdir(parents=True, exist_ok=True)
        (repo / rel).write_text("", encoding="utf-8")
    for args in (["add", "-A"], ["-c", "user.name=t", "-c", "user.email=t@t", "commit", "-qm", "c"]):
        subprocess.run(["git", *args], cwd=repo, check=True, capture_output=True)
    done = subprocess.run(["git", "rev-parse", "HEAD"], cwd=repo, check=True, capture_output=True)
    return done.stdout.decode().strip()


def test_a_new_test_in_the_shared_folder_is_refused_naming_the_share(tmp_path: pathlib.Path) -> None:
    subprocess.run(["git", "init", "-q", str(tmp_path)], check=True)
    main = paths_at(tmp_path, _commit(tmp_path, MAIN))
    assert module_folders.tests_share(main)["share"] == 50.0
    worse = paths_at(tmp_path, _commit(tmp_path, ["tests/test_new.py"]))
    said = refusal(main, worse)
    assert said is not None
    assert "fell from 50.0% to 33.3% (1 of 3)" in said


def test_a_test_moved_into_its_module_folder_passes_and_an_unchanged_share_too() -> None:
    moved = [
        "src/dev_org/a/module.toml",
        "src/dev_org/a/tests/test_a.py",
        "src/dev_org/a/tests/test_shared.py",
    ]
    assert refusal(MAIN, moved) is None
    assert refusal(MAIN, MAIN) is None
    assert refusal([], MAIN) is None


def test_no_fewer_test_files_lie_inside_module_folders_than_on_main() -> None:
    """The guard on this repository: CI runs it in the normal suite."""
    base = base_of(ROOT)
    if base is None:
        pytest.skip("no main to find the branch's base; fetch main to run the quality ratchet")
    said = refusal(paths_at(ROOT, base), module_folders.checkout_paths(ROOT))
    assert said is None, said
