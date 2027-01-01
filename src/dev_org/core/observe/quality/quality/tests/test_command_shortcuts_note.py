"""The note on the commands' shortcuts agrees with the measure on main (issue #3856).

``docs/design/command-shortcuts.md`` lists every import from an interface into
an adapter by area, and proposes a front door per area with the commands that
use it. These tests measure the source the way ``dev-org quality --json`` does
and hold the note to it: its rows are the measured shortcuts, each door it names
is imported by the commands it lists, and it names the commit it was read on.
"""

from __future__ import annotations

import re
import subprocess
from pathlib import Path

from dev_org.adapters.agents.quality_python import PythonAdapter
from dev_org.core.observe.quality.quality import measure as quality
from dev_org.core.observe.quality.quality import profile as quality_profile

ROOT = Path(__file__).resolve().parents[7]
NOTE = ROOT / "docs" / "design" / "command-shortcuts.md"
SYNC = ROOT / "scripts" / "sync_documented_output.py"


def _rows(heading: str) -> list[list[str]]:
    """The body rows of the table under the level-two ``heading``."""
    lines = NOTE.read_text(encoding="utf-8").splitlines()
    start = lines.index(f"## {heading}")
    rows: list[list[str]] = []
    for line in lines[start + 1 :]:
        if line.startswith("## "):
            break
        if line.startswith("|"):
            rows.append([cell.strip() for cell in line.strip("|").split("|")])
    return rows[2:]


def _paths(cell: str) -> list[str]:
    return re.findall(r"`(src/dev_org/[^`]+)`", cell)


def _file(path: object) -> str:
    """``path`` as the note writes it, from the repository root."""
    tail = Path(str(path)).as_posix().split("src/dev_org/")[-1]
    return f"src/dev_org/{tail}"


def test_the_note_lists_every_shortcut_the_measure_finds() -> None:
    doc = quality.measure(
        ROOT / "src" / "dev_org", adapter=PythonAdapter(), profile=quality_profile.load(ROOT)
    )
    measured = sorted(
        (_file(line["file"]), str(line["line"]), line["name"])
        for module in doc["modules"]
        for line in module.get("shortcut_lines") or []
    )
    noted = sorted((row[2].strip("`"), row[3], row[4]) for row in _rows("Shortcut lines"))
    assert noted == measured, "the note's rows differ from the measure"
    assert len(noted) == doc["system"]["shortcuts"]
    total = re.search(r"Total (\d+)\.", NOTE.read_text(encoding="utf-8"))
    assert total is not None
    assert int(total.group(1)) == doc["system"]["shortcuts"]


def _door_name(path: str) -> str:
    return Path(path).stem


def test_each_door_is_used_by_the_commands_it_names() -> None:
    rows = _rows("Front doors by area")
    assert rows, "the note proposes no door"
    for area, door, _names, users, verdict in rows:
        door_path = _paths(door)[0]
        assert (ROOT / door_path).is_file(), f"{area}: {door_path} does not exist"
        commands = _paths(users)
        for command in commands:
            text = (ROOT / command).read_text(encoding="utf-8")
            assert _door_name(door_path) in text, f"{area}: {command} does not use {door_path}"
        assert verdict == ("one user" if len(commands) == 1 else "door"), f"{area}: verdict {verdict!r}"


def test_the_note_names_its_commit_and_the_sync_leaves_it_alone() -> None:
    commit = re.search(r"- Commit: `([0-9a-f]{7,40})` on main", NOTE.read_text(encoding="utf-8"))
    assert commit is not None, "the note does not say which commit it was measured on"
    subprocess.run(["git", "-C", str(ROOT), "cat-file", "-e", f"{commit.group(1)}^{{commit}}"], check=True)
    before = NOTE.read_bytes()
    assert "$ dev-org modules" not in before.decode(), "the sync script would rewrite a block in the note"
    subprocess.run(["uv", "run", "python", str(SYNC), "--check"], cwd=ROOT, check=False, capture_output=True)
    assert NOTE.read_bytes() == before
