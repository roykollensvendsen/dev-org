"""Every ``--help`` has the parts of CLI-R29, in their order (issues #6129, #6611).

Purpose, usage, at most three sentences, examples, options, exit codes, see
also. The test walks the command table of CLI-R30, so a new command is read
the day it lands, and a fault names the command and the part.
"""

from __future__ import annotations

import contextlib
import functools
from typing import TYPE_CHECKING

from dev_org.cli import COMMANDS, build_parser
from dev_org.cli_shell import HELP_WIDTH
from dev_org.commands.help import MOST_SENTENCES, sentences

if TYPE_CHECKING:
    import argparse

    import pytest

#: Each part a heading opens, as the line starts and as a fault names it.
_HEADINGS = (
    ("Examples", "examples"),
    ("Options", "options"),
    ("Exit codes", "exit codes"),
    ("See also", "see also"),
)

#: Every part of a page, in the order CLI-R29 gives them.
_ORDER = ("purpose", "usage", "sentences", *(part for _, part in _HEADINGS))

#: The parts every page must have: all but the sentences, which may be none.
_REQUIRED = tuple(part for part in _ORDER if part != "sentences")


@functools.cache
def _parser() -> argparse.ArgumentParser:
    """One parser for every page: the width is read when a page is printed."""
    return build_parser()


def _page(name: str, capsys: pytest.CaptureFixture[str]) -> str:
    """What ``dev-org <name> --help`` prints."""
    with contextlib.suppress(SystemExit):
        _parser().parse_args([name, "--help"])
    return capsys.readouterr().out


def _heading(line: str) -> str | None:
    """The part ``line`` opens, or ``None`` when it opens none."""
    return next((part for start, part in _HEADINGS if line.startswith(start)), None)


def _parts(page: str) -> list[tuple[str, str]]:
    """Each part of ``page`` and its text, in the order they stand."""
    found: list[tuple[str, list[str]]] = [("purpose", [])]
    for line in page.splitlines():
        part = "usage" if line.startswith("usage:") else _heading(line)
        if part is None and found[-1][0] == "usage" and not line.strip():
            part = "sentences"
        if part is None:
            found[-1][1].append(line)
        else:
            found.append((part, [line]))
    return [(part, "\n".join(lines).strip()) for part, lines in found if lines]


def _order_fault(names: list[str]) -> str | None:
    """The first part of ``names`` that stands before one it should follow."""
    ranks = [_ORDER.index(name) for name in names]
    late = next((i for i in range(1, len(ranks)) if ranks[i] < ranks[i - 1]), None)
    return None if late is None else f"its {names[late]} part stands after its {names[late - 1]} part"


def _fault(page: str) -> str | None:
    """Why ``page`` breaks CLI-R29, or ``None`` when it keeps it."""
    parts = dict(_parts(page))
    names = [name for name, _ in _parts(page)]
    missing = [part for part in _REQUIRED if part not in parts]
    if missing:
        return f"it has no {missing[0]} part"
    told = len(sentences(parts.get("sentences", "")))
    if told > MOST_SENTENCES:
        return f"its sentences part says {told} sentences, more than {MOST_SENTENCES}"
    return _order_fault(names)


def _broken(pages: dict[str, str]) -> list[str]:
    """One line per command whose page breaks CLI-R29, naming the command and the fault."""
    faults = {name: _fault(page) for name, page in pages.items()}
    return [f"dev-org {name} --help: {fault}" for name, fault in faults.items() if fault]


def test_every_command_help_has_its_parts_in_order(
    monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    """CLI-R29: each command of the table prints purpose, usage, sentences and the rest in order."""
    monkeypatch.setenv("COLUMNS", str(HELP_WIDTH))
    broken = _broken({name: _page(name, capsys) for name in COMMANDS})
    assert not broken, "\n".join(broken)


def test_every_see_also_names_a_command_of_the_table(
    monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    """CLI-R29: a command a page sends the reader to is one they can type."""
    monkeypatch.setenv("COLUMNS", str(HELP_WIDTH))
    unknown: list[str] = []
    for name in COMMANDS:
        seen = dict(_parts(_page(name, capsys)))["see also"]
        unknown += [f"dev-org {name} --help: {item}" for item in _seen_commands(seen) if item not in COMMANDS]
    assert unknown == []


def _seen_commands(part: str) -> list[str]:
    """The command words a see-also part names, its line breaks read as spaces."""
    items = " ".join(part.removeprefix("See also:").split()).split(", ")
    return [item.removeprefix("dev-org ") for item in items]


_GOOD = (
    "say what it does\n\nusage: dev-org x [-h]\n\nOne sentence. Two.\n\n"
    "Examples\n  dev-org x\n\nOptions:\n  -h, --help  help\n\nExit codes: 0 done.\nSee also: dev-org y"
)


def test_the_check_passes_a_page_in_order() -> None:
    """CLI-R29: a page with every part in its place has no fault."""
    assert _fault(_GOOD) is None


def test_the_check_names_a_part_out_of_order() -> None:
    """CLI-R29: a part before one it should follow is named with the part it follows."""
    swapped = (
        "say it\n\nusage: dev-org x\n\nOptions:\n  -h  help\n\nExamples\n  dev-org x\n"
        "Exit codes: 0 done.\nSee also: dev-org y"
    )
    assert _fault(swapped) == "its examples part stands after its options part"
    usage_first = _GOOD.replace("say what it does\n\n", "", 1)
    assert _fault(usage_first) == "it has no purpose part"


def test_the_check_names_a_missing_exit_code_part() -> None:
    """CLI-R29: a page without exit codes is named for that part."""
    assert _fault(_GOOD.replace("Exit codes: 0 done.\n", "")) == "it has no exit codes part"


def test_the_check_names_a_missing_examples_or_see_also_part() -> None:
    """CLI-R29: a page without examples, or without the commands to see also, is named for that part."""
    assert _fault(_GOOD.replace("Examples\n  dev-org x\n\n", "")) == "it has no examples part"
    assert _fault(_GOOD.replace("\nSee also: dev-org y", "")) == "it has no see also part"
    assert _fault(_GOOD.replace("Options:\n  -h, --help  help\n\n", "")) == "it has no options part"


def test_the_check_refuses_more_than_three_sentences_before_the_examples() -> None:
    """CLI-R29: four sentences between usage and examples are one too many."""
    wordy = _GOOD.replace("One sentence. Two.", "One. Two. Three. Four.")
    assert _fault(wordy) == "its sentences part says 4 sentences, more than 3"
    assert _fault(_GOOD.replace("One sentence. Two.", "One. Two. Three.")) is None


def test_a_fault_names_the_command_and_the_part_out_of_order() -> None:
    """CLI-R29: the failure line says which command broke the order, and at which part."""
    swapped = _GOOD.replace("Exit codes: 0 done.\n", "").replace("Options:", "Exit codes: 0 done.\nOptions:")
    assert _broken({"good": _GOOD, "swapped": swapped}) == [
        "dev-org swapped --help: its options part stands after its exit codes part"
    ]


def test_a_fault_names_the_command_that_says_too_many_sentences() -> None:
    """CLI-R29: the failure line names the command whose text before its examples is too long."""
    wordy = _GOOD.replace("One sentence. Two.", "One. Two. Three. Four.")
    assert _broken({"wordy": wordy}) == [
        "dev-org wordy --help: its sentences part says 4 sentences, more than 3"
    ]
