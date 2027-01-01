"""The labels the loop knows: the BOARD-R9 table, and its creation at start.

The loop knows exactly the labels of the BOARD-R9 table and no others
(BOARD-R9): a missing one is created with the description the table
shows, at loop start, and an ``area:`` label is never created. These
tests read the table from the specification page at test time, so the
module and the page cannot drift apart, and they prove the creation
path the loop start takes.
"""

from __future__ import annotations

import ast
import json
import re
import subprocess
from pathlib import Path
from typing import TYPE_CHECKING

from dev_org import cli
from dev_org.core.merge.gate import pr_risk
from dev_org.core.observe.quality.quality.measure import import_edges, measure, module_of
from dev_org.core.observe.quality.quality.profile import load
from dev_org.model.names.labels import LABELS, ensure, label_names, missing, priority_label, type_labels
from dev_org.service.journal.quality_reading import python_adapter

if TYPE_CHECKING:
    from dev_org.model.contracts.adapter_contracts.language import FileFacts

ROOT = Path(__file__).resolve().parents[7]
SPEC_PAGE = ROOT / "spec" / "surfaces" / "board-and-issues.md"


def _spec_label_table() -> list[tuple[str, str]]:
    """The BOARD-R9 table read from the specification page: name, description."""
    lines = SPEC_PAGE.read_text().splitlines()
    start = next(i for i, line in enumerate(lines) if line.startswith("**BOARD-R9**"))
    end = next(i for i in range(start + 1, len(lines)) if lines[i].startswith("**BOARD-R10**"))
    table: list[tuple[str, str]] = []
    for line in lines[start:end]:
        match = re.match(r"^\| `([^`]+)` \| ([^|]+) \|", line)
        if match is not None:
            table.append((match.group(1), match.group(2).strip()))
    return table


def test_the_label_table_is_the_table_of_board_r9():
    """The fixed labels, in the table's order, with the page's descriptions."""
    spec = [(name, words) for name, words in _spec_label_table() if not name.startswith("area:")]
    assert [(label.name, label.description) for label in LABELS] == spec
    # An area: label is the writer's own words: known, but never created.
    assert not any(label.name.startswith("area:") for label in LABELS)
    assert any(name.startswith("area:") for name, _ in _spec_label_table())


def test_missing_names_only_what_the_table_lacks():
    """An existing label is never returned; an area: label is never proposed."""
    have = {label.name for label in LABELS} - {"ready", "prio:1"}
    assert tuple(label.name for label in missing(have)) == ("prio:1", "ready")


def test_ensure_creates_each_missing_label_with_its_description():
    """The creation policy: one call per missing label, with the table's words."""
    have = {"ready"}
    created: list[tuple[str, str]] = []

    made = ensure(have, lambda name, description: created.append((name, description)))

    descriptions = {label.name: label.description for label in LABELS}
    assert made == tuple(label.name for label in LABELS if label.name != "ready")
    assert created == [(name, descriptions[name]) for name in made]
    assert not any(name.startswith("area:") for name, _ in created)


def test_type_and_priority_labels_are_read_from_the_table_only():
    """Exactly one type and one priority label; anything else is not guessed."""
    assert type_labels({"type:delivery"}) == ("type:delivery",)
    assert type_labels({"type:delivery", "type:epic"}) == ("type:delivery", "type:epic")
    assert type_labels({"type:custom"}) == ()
    assert priority_label({"prio:2"}) == "prio:2"
    assert priority_label({"prio:1", "prio:2"}) is None
    assert priority_label({"prio:9"}) is None


def test_the_loop_start_creates_the_missing_labels(monkeypatch):
    """BOARD-R9 at start: the missing labels are created with their descriptions.

    The loop start reads the repository's labels through the gh CLI and
    creates each missing one of the table with the description the table
    shows. An existing label is left alone, and an area: label is never
    created.
    """
    listed = [{"name": label.name} for label in LABELS if label.name in ("ready", "type:delivery")]
    creates: list[list[str]] = []

    def fake_gh() -> str:
        return "gh"

    def fake_run(cmd, **kwargs):
        del kwargs
        if "list" in cmd:
            stdout = json.dumps(listed)
        else:
            creates.append(cmd)
            stdout = ""
        return type("R", (), {"returncode": 0, "stdout": stdout, "stderr": ""})()

    monkeypatch.setattr(cli, "_gh", fake_gh)
    monkeypatch.setattr(subprocess, "run", fake_run)

    made = cli._ensure_loop_labels("owner/repo")  # noqa: SLF001 - the loop start's own step

    descriptions = {label.name: label.description for label in LABELS}
    assert made == tuple(label.name for label in LABELS if label.name not in ("ready", "type:delivery"))
    assert [cmd[3] for cmd in creates] == list(made)  # gh label create <name> ...
    assert all(cmd[6] == "--description" and cmd[7] == descriptions[cmd[3]] for cmd in creates)
    assert not any(cmd[3].startswith("area:") for cmd in creates)


def test_the_loop_start_leaves_the_labels_alone_when_the_board_is_unreadable(monkeypatch):
    """Best effort: an unreadable board leaves the loop to run as before."""

    def fake_gh() -> str:
        return "gh"

    def fake_run(cmd, **kwargs):
        del cmd, kwargs
        return type("R", (), {"returncode": 1, "stdout": "", "stderr": "no board"})()

    monkeypatch.setattr(cli, "_gh", fake_gh)
    monkeypatch.setattr(subprocess, "run", fake_run)

    assert cli._ensure_loop_labels("owner/repo") == ()  # noqa: SLF001
    assert cli._ensure_loop_labels("local:/tmp/board") == ()  # noqa: SLF001


def test_label_names_live_in_the_labels_module_and_nowhere_in_the_merge_risk():
    """Label data becomes names in the labels module; the merge risk no longer offers it (issue #4204)."""
    raw = [{"name": "ready"}, "needs:human", {"name": ""}, {"color": "red"}]

    assert label_names(raw) == ["ready", "needs:human"]
    assert label_names(None) == []
    assert not hasattr(pr_risk, "label_names")


def test_the_hold_on_red_ci_reads_label_names_without_the_merge_risk():
    """The hold on red CI imports the labels module, never the merge risk and its merge pass (issue #4204)."""
    tree = ast.parse((ROOT / "src" / "dev_org" / "core" / "merge" / "gate" / "ci_hold.py").read_text())
    imported = {node.module for node in ast.walk(tree) if isinstance(node, ast.ImportFrom)}

    assert "dev_org.model.names.labels" in imported
    assert "dev_org.core.merge.gate.pr_risk" not in imported


def test_a_change_to_the_merge_pass_no_longer_reaches_the_hold_on_red_ci():
    """The coupling measure counts what the hold needs: the label rules, never the merge (issue #4204).

    Before the move the hold reached the whole merge pass, over forty modules.
    """
    doc = measure(ROOT / "src" / "dev_org", adapter=python_adapter(), profile=load(ROOT))
    row = next(row for row in doc["modules"] if row["module"] == "core.merge.gate.ci_hold")

    assert row["reach"] <= 4


def _modules_reached_from(start: str) -> set[str]:
    """Every module ``start`` depends on through imports, read the way the quality measure reads them."""
    profile = load(ROOT)
    adapter = python_adapter()
    src = ROOT / "src" / "dev_org"
    read: dict[str, list[FileFacts]] = {}
    for path in adapter.files(src):
        read.setdefault(module_of(path.relative_to(src), profile), []).append(adapter.read(src, path))
    edges = import_edges(read, profile)
    seen: set[str] = set()
    stack = [start]
    while stack:
        current = stack.pop()
        for importer, imported in edges:
            if importer == current and imported not in seen:
                seen.add(imported)
                stack.append(imported)
    return seen


def test_the_stall_watch_no_longer_depends_on_the_merge_risk():
    """The stall watch takes only the hold's wording, so it skips the merge risk (issues #4204, #4938)."""
    reached = _modules_reached_from("core.observe.watch.stall")

    assert "core.merge.gate.ci_hold_text" in reached
    assert "core.merge.gate.pr_risk" not in reached


def _label_names_sources(path: Path) -> set[str]:
    """The modules a source file takes ``label_names`` from."""
    tree = ast.parse(path.read_text())
    return {
        str(node.module)
        for node in ast.walk(tree)
        if isinstance(node, ast.ImportFrom) and "label_names" in {alias.name for alias in node.names}
    }


def test_every_user_takes_label_names_from_the_labels_module():
    """No source file takes label_names from anywhere but the labels module (issue #4204)."""
    users = {
        str(path.relative_to(ROOT)): _label_names_sources(path)
        for path in (ROOT / "src" / "dev_org").rglob("*.py")
        if _label_names_sources(path)
    }

    assert len(users) >= 3
    assert all(sources == {"dev_org.model.names.labels"} for sources in users.values()), users
