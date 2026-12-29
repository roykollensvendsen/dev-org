"""What each module's own folder holds, and the ratchet on its share of tests (issue #5856)."""

from __future__ import annotations

import asyncio
import pathlib
import subprocess
from typing import Any

import pytest
from textual.app import App, ComposeResult

from dev_org.commands import quality as quality_command
from dev_org.core.quality import module_folders
from dev_org.tui.quality.screen import QualityTab

ROOT = pathlib.Path(__file__).resolve().parents[5]

#: A small tree: one module holding all four parts, a nested one holding only its agent file.
TREE = (
    "src/pkg/a/module.toml",
    "src/pkg/a/AGENTS.md",
    "src/pkg/a/SPEC.md",
    "src/pkg/a/docs/how.md",
    "src/pkg/a/tests/test_a.py",
    "src/pkg/a/tests/helper.py",
    "src/pkg/a/b/module.toml",
    "src/pkg/a/b/AGENTS.md",
    "src/pkg/a/b/code.py",
    "src/pkg/c/module.toml",
    "src/pkg/c/code.py",
    "tests/test_shared_one.py",
    "tests/test_shared_two.py",
    "tests/test_shared_three.py",
    "scripts/test_not_counted.py",
)


def _rows(part: dict[str, Any]) -> dict[str, dict[str, Any]]:
    return {row["module"]: row for row in part["modules"]}


def test_each_module_row_says_what_its_own_folder_holds_and_the_deepest_folder_owns_a_file() -> None:
    part = module_folders.from_paths(TREE)

    rows = _rows(part)
    assert rows["a"] == {"module": "a", "tests": True, "rules": True, "docs": True, "agent": True}
    assert rows["a.b"] == {"module": "a.b", "tests": False, "rules": False, "docs": False, "agent": True}
    assert rows["c"] == {"module": "c", "tests": False, "rules": False, "docs": False, "agent": False}
    assert part["totals"] == {"modules": 3, "tests": 1, "rules": 1, "docs": 1, "agent": 2}
    assert part["test_files"] == {"inside": 1, "total": 4, "share": 25.0}


def test_a_tree_without_test_files_has_no_share() -> None:
    part = module_folders.from_paths(["src/pkg/a/module.toml"])

    assert part["test_files"] == {"inside": 0, "total": 0, "share": None}
    assert "test files inside 0 of 0 (-)" in module_folders.totals_line(part)


def test_quality_json_carries_the_module_folders_part_of_the_checkout(
    tmp_path: pathlib.Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    for name in TREE:
        (tmp_path / name).parent.mkdir(parents=True, exist_ok=True)
        (tmp_path / name).write_text("", encoding="utf-8")
    monkeypatch.setattr(quality_command, "kept_or_measured", lambda _checkout: {"modules": []})
    monkeypatch.setattr("dev_org.core.quality.deliveries.recent", dict)
    monkeypatch.setattr("dev_org.core.quality_door.recent_delivery_effect", dict)

    doc = quality_command.as_the_tab_sees_it(tmp_path)

    assert doc["module_folders"] == module_folders.from_paths(TREE)


def test_dev_org_quality_prints_the_module_folders_totals(capsys: pytest.CaptureFixture[str]) -> None:
    row = {"grade": "A", "lines": 1, "over_10": 0, "coverage": None}
    doc = {"system": row, "layers": [], "modules": [], "module_folders": module_folders.from_paths(TREE)}

    quality_command.print_lines(doc)

    out = capsys.readouterr().out
    assert "module folders: 3 modules, own tests 1, rules 1, docs 1, agent 2;" in out
    assert "test files inside 1 of 4 (25.0%)" in out


class _Host(App[None]):
    def __init__(self, doc: dict[str, Any]) -> None:
        super().__init__()
        self.doc = doc

    def compose(self) -> ComposeResult:
        async def reader() -> dict[str, Any]:
            return self.doc

        yield QualityTab(reader)

    def on_mount(self) -> None:
        self.query_one(QualityTab).shown()


def test_the_quality_tab_summary_shows_the_module_folders_totals_in_one_line() -> None:
    doc: dict[str, Any] = {
        "system": {"grade": "A"},
        "layers": [],
        "modules": [],
        "module_folders": module_folders.from_paths(TREE),
    }
    seen: list[str] = []

    async def go() -> None:
        async with _Host(doc).run_test(size=(160, 40)) as pilot:
            tab = pilot.app.query_one(QualityTab)
            for _ in range(200):
                if tab.doc:
                    break
                await pilot.pause(0.05)
            await pilot.pause()
            seen.append(str(tab.query_one("#quality_why").render()))

    asyncio.run(go())
    assert module_folders.totals_line(doc["module_folders"]) in seen[0]


def base_of(root: pathlib.Path) -> str | None:
    """The commit on main the branch started from, as the quality ratchet finds it; None when none."""
    for ref in ("origin/main", "main"):
        done = subprocess.run(
            ["git", "merge-base", "HEAD", ref], cwd=root, capture_output=True, text=True, check=False
        )
        if done.returncode == 0 and done.stdout.strip():
            return done.stdout.strip()
    return None


def _listed(*args: str) -> list[str]:
    done = subprocess.run(["git", *args], cwd=ROOT, capture_output=True, text=True, check=True)
    return done.stdout.splitlines()


def share_fell(base: dict[str, Any], head: dict[str, Any]) -> str | None:
    """The refusal when the head's share of test files inside module folders is below the base's."""
    was, now = base["test_files"], head["test_files"]
    if not was["total"] or not now["total"] or now["inside"] * was["total"] >= was["inside"] * now["total"]:
        return None
    return (
        f"the share of test files inside module folders fell from {was['share']}% to {now['share']}%:"
        " put a new test in its module's tests folder, not in the shared tests folder (epic #5765)"
    )


def test_a_lower_share_of_test_files_in_module_folders_is_refused() -> None:
    base = module_folders.from_paths(TREE)
    head = module_folders.from_paths([*TREE, "tests/test_shared_four.py"])

    assert share_fell(base, head) == (
        "the share of test files inside module folders fell from 25.0% to 20.0%:"
        " put a new test in its module's tests folder, not in the shared tests folder (epic #5765)"
    )
    assert share_fell(base, module_folders.from_paths([*TREE, "src/pkg/c/tests/test_c.py"])) is None
    assert share_fell(base, base) is None


def test_this_change_keeps_the_share_of_test_files_in_module_folders_at_main_s_or_above() -> None:
    base = base_of(ROOT)
    if base is None:
        pytest.skip("no main to compare with")
    at_main = module_folders.from_paths(_listed("ls-tree", "-r", "--name-only", base))
    here = module_folders.from_paths(_listed("ls-files", "--cached", "--others", "--exclude-standard"))

    refusal = share_fell(at_main, here)

    assert refusal is None, refusal
