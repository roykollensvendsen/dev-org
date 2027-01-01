"""The switch: install, judge in a temporary home, and the four lines (GEN-R31 to GEN-R35).

The hand-over of the generations page: the parent installs the candidate under
``generations/<n>/bin/dev-org``, judges it in a temporary home with its own two
folders and a copy of the installed program, so no run touches the operator's
folders (DEL-R38), and writes the record whole. The owner decides the switch
(GEN-R34); the record's last block is the four lines of GEN-R35 (GEN-E14), and a
refused candidate costs nothing — its record reads ``refused`` with a ``NEXT``
block, and nothing is switched or removed (GEN-E13). The fixtures are the
page's own, read at test time.
"""

from __future__ import annotations

import json
import os
import pathlib
import re

import pytest

from dev_org.core.generation.switch import generation_switch as switch
from dev_org.foundation.state import generations
from dev_org.foundation.state.generation_record import text as record

SPEC = pathlib.Path(__file__).resolve().parents[5] / "spec" / "generations.md"

#: The NEXT sentence of GEN-E13, the refused record's own.
NEXT_TEXT = (
    "The lost example becomes a slice of the build. When it is done, "
    "the scorecard is made again and the record is written anew."
)


def _block(marker: str, fence: str) -> str:
    text = SPEC.read_text()
    found = re.search(rf"```{fence}\n(.*?)```", text[text.index(marker) :], re.DOTALL)
    assert found, f"{marker} has no {fence} block"
    return found.group(1)


@pytest.fixture
def twin() -> dict:
    """The twin of GEN-E15, without the decision surface: verdict, say, needs_you.

    The measured part — what was built, under what budget, judged by what, and
    the scorecard — stays as the parent wrote it; the decision surface is what
    this slice places (GEN-R34).
    """
    base = json.loads(_block("**Example GEN-E15.**", "json"))
    base.pop("verdict")
    base.pop("say")
    base.pop("needs_you")
    return base


@pytest.fixture
def qualified_twin() -> dict:
    """The twin of GEN-E15 whole: the qualified record the page shows."""
    return json.loads(_block("**Example GEN-E15.**", "json"))


@pytest.fixture
def root(tmp_path, monkeypatch) -> pathlib.Path:
    """A state folder of its own, as a test or a candidate under test gets (DEL-R28)."""
    monkeypatch.setenv("XDG_STATE_HOME", str(tmp_path))
    return generations.generations_root()


# ---------------------------------------------------------------------------
# GEN-R35: the four lines, and the record's decision block
# ---------------------------------------------------------------------------


def test_the_four_lines_are_the_lines_of_gen_e14():
    """The switch is four lines, as GEN-E14 prints them; going back is the same four."""
    fixture = _block("**Example GEN-E14.**", "text").splitlines()
    assert fixture == [
        "cd ~/.local/state/dev-org/generations",
        "ln -sfn 1 current",
        "dev-org stop",
        "dev-org doctor && dev-org start",
    ]
    assert switch.four_lines(1) == fixture
    # Going back is the same four lines with the parent's number (GEN-R35).
    assert switch.four_lines(2) == [
        "cd ~/.local/state/dev-org/generations",
        "ln -sfn 2 current",
        "dev-org stop",
        "dev-org doctor && dev-org start",
    ]


def test_the_qualified_records_block_is_the_block_of_gen_e15(qualified_twin):
    """The record's last block, lines for line the page's qualified record prints."""
    lines = qualified_twin["needs_you"][0]["lines"]
    assert switch.switch_block(2, 96) == lines
    # The four lines of GEN-R35 are the block's moving parts: cd, the link,
    # the stop, and the start that waits until status shows the loop stopped.
    for line in switch.four_lines(2):
        assert line in lines


def test_the_switch_question_is_asked_of_the_owner(qualified_twin):
    """GEN-R34: one issue, `Switch to generation <n>?`, answered with `no` at the command line."""
    item = switch.needs_you_item(2, 96)
    assert item == qualified_twin["needs_you"][0]
    assert item["kind"] == "question"
    assert item["asks"] == "Switch to generation 2?"
    assert item["answer_with"] == 'dev-org answer 96 "no"'


def test_qualified_say_is_the_pages_say(qualified_twin):
    assert switch.say_for("qualified", 2) == qualified_twin["say"]
    assert switch.say_for("refused", 2) is None


# ---------------------------------------------------------------------------
# GEN-R34: the parent writes the record; nothing switches by itself
# ---------------------------------------------------------------------------


def test_qualified_record_places_the_decision_and_switches_nothing(twin, qualified_twin, root):
    written = switch.qualified_record(twin, issue=96)
    # The parent keeps the measured part and fills the decision surface: the
    # qualified record is the page's own twin, whole.
    assert written == qualified_twin
    record.validate(written)
    # Nothing switched, nothing installed: the record is a twin the parent
    # writes; the current link is still no one's.
    assert not (root / "current").exists()
    assert not root.exists()


def test_refused_record_costs_nothing_and_reads_refused(twin, root):
    """GEN-E13: a refused record reads refused with a NEXT block; nothing switched or removed."""
    refused = switch.refused_record(twin, next_text=NEXT_TEXT)
    assert refused["verdict"] == "refused"
    assert refused["say"] is None
    assert refused["needs_you"] == []
    record.validate(refused)
    # The record's last block is the NEXT block of GEN-E13, word for word.
    text = record.render(refused)
    fixture = _block("**Example GEN-E13.**", "text").splitlines()
    assert text.rstrip("\n").splitlines()[-2:] == fixture[-2:]
    # Nothing is switched or removed: no current link, nothing under the root.
    assert not root.exists()
    assert not (root / "current").exists()


def test_only_a_refused_record_has_next(twin):
    twin["verdict"] = "qualified"
    twin["next"] = NEXT_TEXT
    with pytest.raises(record.RecordError, match="only a refused record"):
        record.validate(twin)
    refused = dict(twin, verdict="refused")
    record.validate(refused)


# ---------------------------------------------------------------------------
# GEN-R31: the candidate installs under generations/<n>/bin/dev-org
# ---------------------------------------------------------------------------


@pytest.fixture
def program(tmp_path) -> pathlib.Path:
    """A small installed program to copy: what the parent installed the candidate as."""
    path = tmp_path / "tool" / "dev-org"
    path.parent.mkdir()
    path.write_text("#!/bin/sh\necho the candidate\n")
    return path


def test_the_candidate_program_installs_under_the_generation_folder(root, program):
    """GEN-R31, GEN-R32: installed as generations/<n>/bin/dev-org."""
    generations.install_generation(
        root, 1, {"schema": "dev-org.generation.v1", "generation": 1, "verdict": "baseline"}
    )
    installed = generations.install_candidate_program(root, 2, program)
    assert installed == root / "2" / "bin" / "dev-org"
    assert installed.read_text() == program.read_text()


def test_only_the_program_and_the_record_are_written_under_the_generation(root, program):
    generations.install_generation(
        root, 2, {"schema": "dev-org.generation.v1", "generation": 2, "verdict": "qualified"}
    )
    generations.install_candidate_program(root, 2, program)
    relative = sorted(str(path.relative_to(root / "2")) for path in (root / "2").rglob("*") if path.is_file())
    assert relative == ["bin/dev-org", "record.json", "record.txt"]


def test_install_never_moves_the_current_link(root, program):
    """The switch is the owner's; the install only places the program (GEN-R31, GEN-R34)."""
    generations.install_candidate_program(root, 2, program)
    assert generations.read_current(root) is None


def test_the_installed_program_is_a_copy_from_outside(root, program):
    """The plain dev-org never reaches the candidate: the program is copied in, not read out."""
    generations.install_candidate_program(root, 2, program)
    installed = root / "2" / "bin" / "dev-org"
    assert installed.read_text() == program.read_text()
    # The source of the copy lies outside the state folder, so the candidate
    # is not the operator's program reached through the generations root.
    assert generations.generations_root() not in program.parents


# ---------------------------------------------------------------------------
# GEN-R31, GEN-R33: a temporary home with its own two folders and a copy
# ---------------------------------------------------------------------------


def _operator_folders(tmp_path):
    """The operator's two folders, as a test or a candidate finds them (DEL-R28)."""
    config = pathlib.Path(os.environ.get("XDG_CONFIG_HOME", tmp_path / "config"))
    state = pathlib.Path(os.environ.get("XDG_STATE_HOME", tmp_path / "state"))
    config.mkdir(parents=True, exist_ok=True)
    state.mkdir(parents=True, exist_ok=True)
    (config / "sentinel").write_text("mine")
    (state / "sentinel").write_text("mine")
    return config, state


def _snapshot(folder: pathlib.Path) -> dict[str, str]:
    """Every file under a folder, relative name to contents: the DEL-R38 guard."""
    if not folder.exists():
        return {}
    return {
        str(path.relative_to(folder)): path.read_text()
        for path in sorted(folder.rglob("*"))
        if path.is_file()
    }


def test_a_temporary_home_has_two_folders_and_a_copy_of_the_program(tmp_path, program):
    """GEN-R31: each run uses a temporary home with its own two folders and a copy."""
    config, state = _operator_folders(tmp_path)
    before = (_snapshot(config), _snapshot(state))
    with switch.temporary_home(program) as home:
        # The two folders of DEL-R28, under the seams of GEN-R44.
        assert home.config.is_dir()
        assert home.state.is_dir()
        assert home.config.parent != config
        assert home.state.parent != state
        assert os.environ["XDG_CONFIG_HOME"] == str(home.config)
        assert os.environ["XDG_STATE_HOME"] == str(home.state)
        # A copy of the installed program lives inside the home.
        assert home.program.is_file()
        assert home.program.read_text() == program.read_text()
        # The run writes into its own home, not the operator's folders.
        (home.config / "made").write_text("by the run")
        (home.state / "made").write_text("by the run")
    # The temporary home is gone, and the operator's folders are untouched (DEL-R38).
    assert not home.config.exists()
    assert (_snapshot(config), _snapshot(state)) == before


def test_judge_in_a_temporary_home_runs_with_nobody_typing(tmp_path, program):
    """The judge gets the home, runs, and the home is gone when it returns (GEN-R31)."""
    config, state = _operator_folders(tmp_path)
    before = (_snapshot(config), _snapshot(state))
    seen = {}

    def judge(home: switch.Home) -> str:
        # The judge runs with the temporary home's two folders, never the
        # operator's, and a copy of the installed program.
        assert os.environ["XDG_CONFIG_HOME"] == str(home.config)
        assert os.environ["XDG_STATE_HOME"] == str(home.state)
        assert home.program.read_text() == program.read_text()
        seen["home"] = home
        (home.state / "log").write_text("the run's own log")  # in the home, not the operator's
        return "measured"

    result = switch.judge_in_temporary_home(program, judge)
    assert result == "measured"
    # The temporary home is gone, and the operator's folders kept every file
    # they had (DEL-R38): nothing the candidate made reached the operator.
    assert not seen["home"].config.exists()
    assert not seen["home"].state.exists()
    assert (_snapshot(config), _snapshot(state)) == before


def test_the_temporary_home_restores_the_operators_environment(monkeypatch, program):
    monkeypatch.setenv("XDG_CONFIG_HOME", "/operator/config")
    monkeypatch.setenv("XDG_STATE_HOME", "/operator/state")
    with switch.temporary_home(program):
        assert os.environ["XDG_CONFIG_HOME"] != "/operator/config"
    assert os.environ["XDG_CONFIG_HOME"] == "/operator/config"
    assert os.environ["XDG_STATE_HOME"] == "/operator/state"
