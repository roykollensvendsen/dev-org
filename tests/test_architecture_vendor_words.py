"""The core names no company that rents out machines, and none of their words (GEN-R48).

The core, the policy and the state hold dev-org's own rules, which must work
the same whichever supplier a machine comes from. A supplier's word belongs in
the adapter for that service. This test reads every source file in the three
folders, comments and docstrings too, and names the file, the line and the word.
"""

from __future__ import annotations

import pathlib
import re
from typing import TYPE_CHECKING

if TYPE_CHECKING:
    from collections.abc import Iterator, Mapping

SRC = pathlib.Path(__file__).resolve().parents[1] / "src" / "dev_org"
#: The three folders, below ``src/dev_org`` in the layer folders of ADR-DEV-047.
FOLDERS = ("core", "foundation/policy", "foundation/state")
#: Code and the settings that ship beside it; the Markdown guides are not source.
SOURCE_SUFFIXES = {".py", ".toml", ".yml"}
#: Matched inside longer names too, so ``TargonClient`` and ``subnets`` count.
VENDOR_WORDS = re.compile(r"targon|hippius|trajrl|bittensor|subnet", re.IGNORECASE)

#: Files that may hold a supplier's word, as ``path under src/dev_org: reason``.
#: An entry whose file no longer needs it fails the test.
EXCEPTIONS: dict[str, str] = {
    "foundation/state/trace_records/rented_rows.py": (
        "the trace records sat outside the three folders until the layer-folder move "
        "(ADR-DEV-047) put them under foundation/state; the move switches on no check "
        "that was off, so the word waits for its own issue"
    ),
}


def _source_files(src: pathlib.Path) -> Iterator[pathlib.Path]:
    """Every source file in the three folders, in a fixed order."""
    for folder in FOLDERS:
        folder_path = src / folder
        yield from sorted(
            p
            for p in folder_path.rglob("*")
            if p.suffix in SOURCE_SUFFIXES and "tests" not in p.relative_to(folder_path).parts
        )


def _words_in(path: pathlib.Path) -> list[tuple[int, str]]:
    """Each supplier's word in the file at ``path``, with its line number."""
    lines = path.read_text(encoding="utf-8").splitlines()
    return [
        (number, word) for number, line in enumerate(lines, start=1) for word in VENDOR_WORDS.findall(line)
    ]


def vendor_word_faults(src: pathlib.Path, exceptions: Mapping[str, str]) -> list[str]:
    """What breaks the rule under ``src``: each word found, and each exception not needed."""
    found = {path.relative_to(src).as_posix(): _words_in(path) for path in _source_files(src)}
    faults = [
        f"{name}:{number}: {word}"
        for name, words in found.items()
        if name not in exceptions
        for number, word in words
    ]
    stale = [f"{name}: listed exception is no longer needed" for name in exceptions if not found.get(name)]
    return faults + stale


def _plant(src: pathlib.Path, name: str, text: str) -> None:
    """Write a made-up source file ``name`` under ``src``."""
    path = src / name
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(text, encoding="utf-8")


def test_the_core_names_no_supplier() -> None:
    faults = vendor_word_faults(SRC, EXCEPTIONS)
    assert faults == [], "move the supplier's word to its adapter, or say it in neutral words"


def test_every_guarded_folder_is_really_read() -> None:
    """A renamed folder must not leave the rule passing on nothing."""
    names = [path.relative_to(SRC).as_posix() for path in _source_files(SRC)]
    read = {folder for folder in FOLDERS for name in names if name.startswith(f"{folder}/")}
    assert read == set(FOLDERS)


def test_a_made_up_core_file_that_names_a_supplier_is_refused(tmp_path: pathlib.Path) -> None:
    _plant(tmp_path, "core/rent.py", '"""Rent a machine."""\n\nclient = TargonClient()\n')
    _plant(tmp_path, "foundation/policy/deep/limits.py", "# HIPPIUS and Bittensor\n")
    _plant(tmp_path, "foundation/state/module.toml", 'job = "trajrl_machines"\nplace = "subnets"\n')
    _plant(tmp_path, "adapters/gateway/rent.py", "import targon\n")
    assert vendor_word_faults(tmp_path, {}) == [
        "core/rent.py:3: Targon",
        "foundation/policy/deep/limits.py:1: HIPPIUS",
        "foundation/policy/deep/limits.py:1: Bittensor",
        "foundation/state/module.toml:1: trajrl",
        "foundation/state/module.toml:2: subnet",
    ]


def test_an_exception_holds_only_while_its_file_needs_it(tmp_path: pathlib.Path) -> None:
    _plant(tmp_path, "core/needed.py", "import targon\n")
    _plant(tmp_path, "core/clean.py", "import json\n")
    listed = {"core/needed.py": "a reason", "core/clean.py": "a reason", "core/gone.py": "a reason"}
    assert vendor_word_faults(tmp_path, listed) == [
        "core/clean.py: listed exception is no longer needed",
        "core/gone.py: listed exception is no longer needed",
    ]
