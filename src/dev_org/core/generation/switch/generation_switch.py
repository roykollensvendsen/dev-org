"""The switch: install the candidate, judge it in a temporary home, write the record.

Implements the hand-over of the generations page (GEN-R31, GEN-R33, GEN-R34,
GEN-R35). Once the last slice is done, the parent installs the candidate under
``~/.local/state/dev-org/generations/<n>/bin/dev-org`` (GEN-R31, GEN-R32), judges
it in a temporary home with its own two folders (DEL-R28) and a copy of the
installed program, so no run touches the operator's folders (DEL-R38), and writes
the record whole. The owner decides the switch (GEN-R34); the record's last block
is the four lines of GEN-R35, and going back is the same four lines with the
parent's number (GEN-E14).

This module owns the procedure; it does not judge the tiers or the builder test —
:mod:`dev_org.core.generation.build.runner` and the scorecard slices judge those, and the caller
supplies the judge (GEN-R30: the parent judges, a candidate never judges itself).
It never opens a board or a tmux session (GEN-R33), and it never moves the
``current`` link: the switch is the owner's, at the command line, never by voice
(GEN-R34). Only the installed program and the record are written under a
generation's folder, outside any run (GEN-R31).
"""

from __future__ import annotations

import os
import shutil
import tempfile
from collections.abc import Callable, Iterator, Mapping
from contextlib import contextmanager
from dataclasses import dataclass
from pathlib import Path

from dev_org.foundation.state.generation_record import check as record_core

#: The four lines of GEN-R35 / GEN-E14, and their two moving parts.
CD_LINE = "cd ~/.local/state/dev-org/generations"
STOP_LINE = "dev-org stop"
START_LINE = "dev-org doctor && dev-org start"


def link_line(generation: int) -> str:
    """``ln -sfn <n> current``: the one line of the four that names the generation."""
    return f"ln -sfn {generation} current"


def four_lines(generation: int) -> list[str]:
    """The four lines of GEN-R35, as GEN-E14 prints them.

    ``dev-org stop`` stops the loop at once; an attempt already running runs on
    to its own end, and the loop's process exits after it, so the last line
    waits until ``dev-org status`` shows the loop stopped and no attempt
    running. Going back is the same four lines with the parent's number.
    """
    return [CD_LINE, link_line(generation), STOP_LINE, START_LINE]


def switch_block(generation: int, issue: int) -> list[str]:
    """The lines of a qualified record's decision block, as GEN-E15 names them.

    The four lines sit in the middle of the block, between the two sentences
    that say nothing switches by itself and when to run the last line; the
    block ends with the ``No:`` answer (GEN-R34). The block is what the record
    prints as its last block, at the end of the record (GEN-R35).
    """
    return [
        "Nothing switches by itself.",
        "Yes, at the command line:",
        CD_LINE,
        link_line(generation),
        STOP_LINE,
        "When status shows no attempt running:",
        START_LINE,
        f'No: dev-org answer {issue} "no"',
    ]


def needs_you_item(generation: int, issue: int) -> dict[str, object]:
    """The one ``needs_you`` item of a qualified record: the switch question.

    The shape is CLI-E21's plus ``lines``, as GEN-E15 gives it: ``kind`` is
    ``question``, ``asks`` is ``Switch to generation <n>?``, and ``answer_with``
    is the ``No:`` answer. The parent opens one issue for the switch (GEN-R34)
    and places it here.
    """
    return {
        "issue": issue,
        "kind": "question",
        "asks": f"Switch to generation {generation}?",
        "read_first": None,
        "answer_with": f'dev-org answer {issue} "no"',
        "lines": switch_block(generation, issue),
    }


def say_for(verdict: str, generation: int) -> str | None:
    """The voice sentence of a record's verdict (GEN-R39 ``say``).

    Verdict first, as the voice surface reads it; a refused or unfinished
    record carries no sentence.
    """
    if verdict == "qualified":
        return f"Generation {generation} is ready, and at least as good. Switch when you want."
    return None


def qualified_record(twin: Mapping[str, object], *, issue: int) -> dict[str, object]:
    """The record of a candidate the parent judged at least as good (GEN-R34).

    The parent keeps the measured scorecard and fills the decision surface: the
    verdict ``qualified``, the ``say`` sentence, and the one ``needs_you`` item
    that asks ``Switch to generation <n>?`` and prints the four lines. Nothing
    is switched here — the ``current`` link is the owner's, so this returns the
    twin and leaves the installation alone.
    """
    generation = record_core.as_int(twin.get("generation"))
    return {
        **dict(twin),
        "verdict": "qualified",
        "say": say_for("qualified", generation),
        "needs_you": [needs_you_item(generation, issue)],
    }


def refused_record(twin: Mapping[str, object], *, next_text: str) -> dict[str, object]:
    """The record of a candidate that lost: ``refused``, with a ``NEXT`` block.

    A refused candidate costs nothing extra (GEN-E13): the record reads
    ``refused``, carries a ``NEXT`` block saying what becomes the next build's
    work, and nothing is switched or removed (GEN-R39, GEN-E13).
    """
    return {
        **dict(twin),
        "verdict": "refused",
        "say": None,
        "needs_you": [],
        "next": next_text,
    }


# ---------------------------------------------------------------------------
# A temporary home: its own two folders and a copy of the installed program
# ---------------------------------------------------------------------------


@dataclass(frozen=True)
class Home:
    """One temporary home a run of the candidate under test uses (GEN-R31, DEL-R28).

    The two folders of DEL-R28 live here under the seams of GEN-R44:
    ``config`` is XDG_CONFIG_HOME and ``state`` is XDG_STATE_HOME, so a run
    under this home never touches the operator's two folders (DEL-R38).
    ``program`` is a copy of the installed program inside the home.
    """

    config: Path  #: XDG_CONFIG_HOME: what the operator gave it.
    state: Path  #: XDG_STATE_HOME: what it makes.
    program: Path  #: A copy of the installed program, under this home.


@contextmanager
def temporary_home(program: Path) -> Iterator[Home]:
    """A throwaway home for one run: two folders, a copy of the program, gone after.

    Each run of the candidate uses a temporary home with its own two folders
    (DEL-R28) and a copy of the installed program, so no run touches the
    operator's folders (DEL-R38). The home is removed whole when the run ends.
    """
    base = Path(tempfile.mkdtemp(prefix="dev-org-switch-"))
    try:
        config = base / "config"
        state = base / "state"
        config.mkdir()
        state.mkdir()
        bin_dir = config / "bin"
        bin_dir.mkdir()
        copy = bin_dir / "dev-org"
        shutil.copy2(program, copy)
        saved = {name: os.environ.get(name) for name in ("XDG_CONFIG_HOME", "XDG_STATE_HOME")}
        os.environ["XDG_CONFIG_HOME"] = str(config)
        os.environ["XDG_STATE_HOME"] = str(state)
        try:
            yield Home(config=config, state=state, program=copy)
        finally:
            for name, value in saved.items():
                if value is None:
                    os.environ.pop(name, None)
                else:
                    os.environ[name] = value
    finally:
        shutil.rmtree(base, ignore_errors=True)


Judge = Callable[[Home], object]


def judge_in_temporary_home(program: Path, judge: Judge) -> object:
    """Judge the installed program in a temporary home, and report the judge's result.

    The procedure that satisfies GEN-R31: the parent gives the candidate a
    temporary home with its own two folders and a copy of the installed
    program, runs the judge (the suite, the held-out part, the task set, the
    builder set) inside it with nobody typing, and the temporary home is gone
    when the judge returns. Nothing here opens a board, a tmux session, or a
    working copy of the current generation (GEN-R33).
    """
    with temporary_home(program) as home:
        return judge(home)


__all__ = [
    "CD_LINE",
    "START_LINE",
    "STOP_LINE",
    "Home",
    "Judge",
    "four_lines",
    "judge_in_temporary_home",
    "link_line",
    "needs_you_item",
    "qualified_record",
    "refused_record",
    "say_for",
    "switch_block",
    "temporary_home",
]
