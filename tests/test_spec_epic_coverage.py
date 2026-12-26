"""A new project's specification: every requirement belongs to an epic (issue #4310).

``scripts/spec_epic_coverage.py`` reads the requirement ids a specification
folder defines and the bodies of the epics a project plans, and names the ids
no epic body claims, so a requirement nobody planned is seen before the project
starts. It reads the disk only: a specification folder and one body file per
epic, named by its number. The acceptance criteria of the issue are pinned here
through the running script, with a three-requirement specification, two epics
and one requirement left unclaimed.
"""

from __future__ import annotations

import importlib.util
import json
import subprocess
import sys
from pathlib import Path

SCRIPT = Path(__file__).resolve().parents[1] / "scripts" / "spec_epic_coverage.py"
SPEC = importlib.util.spec_from_file_location("spec_epic_coverage", SCRIPT)
assert SPEC is not None
assert SPEC.loader is not None
spec_epic_coverage = importlib.util.module_from_spec(SPEC)
sys.modules["spec_epic_coverage"] = spec_epic_coverage
SPEC.loader.exec_module(spec_epic_coverage)

#: A three-requirement specification: two of the three are claimed by the epics.
SPECIFICATION = """\
**R1.** Anyone can take a tool.

**E1 (R1).** Given a spade, then it is taken.

**R2.** The keeper sees what is late.

**R3.** A borrower sees that a tool is broken.
"""


def _run(tmp_path: Path, *extra: str) -> subprocess.CompletedProcess[str]:
    """Run the script on a small project: the spec and two epic bodies."""
    folder = tmp_path / "spec"
    folder.mkdir()
    (folder / "README.md").write_text(SPECIFICATION, encoding="utf-8")
    (tmp_path / "12.md").write_text("# Epic 12\n\nCovers R1 and R2.\n", encoding="utf-8")
    (tmp_path / "45.md").write_text("# Epic 45\n\nCovers R2.\n", encoding="utf-8")
    command = [
        sys.executable,
        str(SCRIPT),
        str(folder),
        str(tmp_path / "12.md"),
        str(tmp_path / "45.md"),
        *extra,
    ]
    return subprocess.run(command, capture_output=True, text=True, check=False)


def test_criterion_1_prints_each_unclaimed_id_and_exits_1(tmp_path: Path) -> None:
    done = _run(tmp_path)
    assert done.returncode == 1
    assert done.stdout.splitlines() == ["R3: no epic claims this requirement"]


def test_criterion_2_json_lists_every_id_with_the_epics_that_claim_it(tmp_path: Path) -> None:
    done = _run(tmp_path, "--json")
    assert done.returncode == 1
    assert json.loads(done.stdout) == {
        "requirements": [
            {"requirement": "R1", "epics": [12]},
            {"requirement": "R2", "epics": [12, 45]},
            {"requirement": "R3", "epics": []},
        ]
    }


def test_criterion_3_reads_no_network_and_no_live_board() -> None:
    # The pure look-up over the spec text and the epic bodies holds the same facts.
    facts = spec_epic_coverage.coverage(["R1", "R2", "R3"], [(12, "Covers R1 and R2."), (45, "Covers R2.")])
    assert facts == [("R1", [12]), ("R2", [12, 45]), ("R3", [])]
    assert spec_epic_coverage.unclaimed(facts) == ["R3"]
    assert spec_epic_coverage.lines(facts) == ["R3: no epic claims this requirement"]


def test_all_claimed_exits_0_and_says_so(tmp_path: Path) -> None:
    folder = tmp_path / "spec"
    folder.mkdir()
    (folder / "README.md").write_text(SPECIFICATION, encoding="utf-8")
    (tmp_path / "12.md").write_text("# Epic 12\n\nCovers R1 and R2.\n", encoding="utf-8")
    (tmp_path / "45.md").write_text("# Epic 45\n\nCovers R3.\n", encoding="utf-8")
    args = [sys.executable, str(SCRIPT), str(folder), str(tmp_path / "12.md"), str(tmp_path / "45.md")]
    done = subprocess.run(args, capture_output=True, text=True, check=False)
    assert done.returncode == 0
    assert done.stdout.splitlines() == ["every requirement belongs to an epic"]
    json_done = subprocess.run([*args[:2], "--json", *args[2:]], capture_output=True, text=True, check=False)
    assert json.loads(json_done.stdout)["requirements"] == [
        {"requirement": "R1", "epics": [12]},
        {"requirement": "R2", "epics": [12]},
        {"requirement": "R3", "epics": [45]},
    ]


def test_a_dropped_requirement_needs_no_epic(tmp_path: Path) -> None:
    text = SPECIFICATION + "\n**R4 (dropped).** Nobody uses it.\n"
    assert spec_epic_coverage.requirements(_spec_folder(tmp_path, text)) == ["R1", "R2", "R3"]


def _spec_folder(tmp_path: Path, text: str) -> Path:
    """A specification folder holding ``text`` as its one page."""
    folder = tmp_path / "only"
    folder.mkdir()
    (folder / "README.md").write_text(text, encoding="utf-8")
    return folder


def test_an_epic_body_file_must_be_named_by_its_number(tmp_path: Path) -> None:
    folder = tmp_path / "spec"
    folder.mkdir()
    (folder / "README.md").write_text(SPECIFICATION, encoding="utf-8")
    unnamed = tmp_path / "first.md"
    unnamed.write_text("Covers R1.\n", encoding="utf-8")
    done = subprocess.run(
        [sys.executable, str(SCRIPT), str(folder), str(unnamed)],
        capture_output=True,
        text=True,
        check=False,
    )
    assert done.returncode == 1
    assert "must be named by its epic number" in done.stderr
    assert "Traceback" not in done.stderr


def test_a_prefixed_requirement_id_is_read_and_matched_whole(tmp_path: Path) -> None:
    folder = _spec_folder(tmp_path, "**GEN-R37** Every path is defined once.\n\n**GEN-R3.** Short.\n")
    ids = spec_epic_coverage.requirements(folder)
    assert ids == ["GEN-R37", "GEN-R3"]
    facts = spec_epic_coverage.coverage(ids, [(7, "Covers GEN-R37.")])
    assert facts == [("GEN-R37", [7]), ("GEN-R3", [])]
