#!/usr/bin/env python3
"""Run a pytest selection once with dev-org's two folders read-only (issue #5086).

DEL-R38 leaves one gap: a child that is not Python is caught only by the
folder snapshot, which lists the tests that might have written, never the one
that did. This trial runs the selection inside ``bwrap`` with the state and
config folders of ``dev_org.state.forms`` mounted read-only, and ``strace``
watching every file call. Each refused write is printed as one line, the
test, the program and the path, and the run ends on ``refused writes: <n>``.
Without ``bwrap`` it prints ``mount sandbox not available`` and exits 3.

    uv run python scripts/readonly_suite_trial.py tests/
    uv run python scripts/readonly_suite_trial.py tests/test_x.py -- -q

The checkout being tested stays writable even when it lies inside a
read-only folder, since the run's own caches belong to it.
"""

from __future__ import annotations

import contextlib
import dataclasses
import os
import re
import shutil
import subprocess
import sys
import tempfile
from pathlib import Path
from typing import TYPE_CHECKING

from dev_org.state import forms

if TYPE_CHECKING:
    from collections.abc import Iterable

#: Where each test's marker is opened, so the trace says which test a process runs.
MARKER = "/.devorg-readonly-trial/"

#: The exit code when the mount sandbox cannot run here.
NO_SANDBOX = 3

_LINE = re.compile(r"^(\d+)\s+(.*)$")
_STRING = re.compile(r'"((?:[^"\\]|\\.)*)"')
_CHILD = re.compile(r"^(?:clone3?|v?fork)\(.*\)\s*=\s*(\d+)$")


def pytest_runtest_logstart(nodeid: str) -> None:
    """Open the test's marker path, so the trace names the test this process now runs."""
    with contextlib.suppress(OSError):
        os.close(os.open(MARKER + nodeid, os.O_RDONLY))


@dataclasses.dataclass(frozen=True)
class Refusal:
    """One write the read-only mount refused: which test, which program, which path."""

    test: str
    program: str
    path: str

    def line(self) -> str:
        """The one line printed for this refusal."""
        return f"refused: {self.test}  {self.program}  {self.path}"


@dataclasses.dataclass
class Trace:
    """Reads an ``strace -f`` log in order, keeping each process's test and program."""

    tests: dict[str, str] = dataclasses.field(default_factory=dict)
    programs: dict[str, str] = dataclasses.field(default_factory=dict)
    pending: dict[str, str] = dataclasses.field(default_factory=dict)
    refusals: list[Refusal] = dataclasses.field(default_factory=list)

    def read(self, lines: Iterable[str]) -> list[Refusal]:
        """Every refused write in the log, in the order they happened."""
        for raw in lines:
            found = _LINE.match(raw.rstrip("\n"))
            if found:
                self._call(found.group(1), self._joined(found.group(1), found.group(2)))
        return self.refusals

    def _joined(self, pid: str, text: str) -> str:
        """The whole call, joining a call strace split into unfinished and resumed halves."""
        if text.endswith("<unfinished ...>"):
            self.pending[pid] = text.removesuffix("<unfinished ...>")
            return ""
        if text.startswith("<... ") and "resumed>" in text:
            return self.pending.pop(pid, "") + text.split("resumed>", 1)[1]
        return text

    def _call(self, pid: str, call: str) -> None:
        """Note what one finished call says about its process."""
        child = _CHILD.match(call)
        if child:
            self._inherit(pid, child.group(1))
        elif call.startswith("execve(") and call.endswith("= 0"):
            self.programs[pid] = _program(call)
        elif MARKER in call:
            self.tests[pid] = _first_string(call).removeprefix(MARKER)
        elif "= -1 EROFS" in call:
            self.refusals.append(self._refusal(pid, call))

    def _inherit(self, parent: str, child: str) -> None:
        """A new process runs its parent's test and program until it says otherwise."""
        if parent in self.tests:
            self.tests.setdefault(child, self.tests[parent])
        if parent in self.programs:
            self.programs.setdefault(child, self.programs[parent])

    def _refusal(self, pid: str, call: str) -> Refusal:
        """The refusal one failed call stands for."""
        test = self.tests.get(pid, "?")
        return Refusal(test, self.programs.get(pid, "?"), _first_string(call))


def _first_string(call: str) -> str:
    """The first quoted string in a traced call, which is its path."""
    found = _STRING.search(call)
    return found.group(1) if found else "?"


def _program(call: str) -> str:
    """The program an ``execve`` started, by the last part of its path."""
    return Path(_first_string(call)).name


def sandbox_available() -> bool:
    """Whether ``bwrap`` and ``strace`` are here and ``bwrap`` can make a mount."""
    if not (shutil.which("bwrap") and shutil.which("strace")):
        return False
    probe = subprocess.run(["bwrap", "--dev-bind", "/", "/", "true"], capture_output=True, check=False)
    return probe.returncode == 0


def bwrap_command(folders: list[Path], checkout: Path) -> list[str]:
    """The ``bwrap`` words: everything as it is, the folders read-only, the checkout writable."""
    words = ["bwrap", "--dev-bind", "/", "/"]
    for folder in folders:
        words += ["--ro-bind-try", str(folder), str(folder)]
    if any(checkout.is_relative_to(folder) for folder in folders):
        words += ["--bind", str(checkout), str(checkout)]
    return words


def trial_command(selection: list[str], log: Path, checkout: Path) -> list[str]:
    """The whole command: ``bwrap`` around ``strace`` around pytest with the marker plugin."""
    folders = [forms.state_dir().resolve(), forms.config_dir().resolve()]
    watch = ["strace", "-f", "-qq", "-s", "4096", "-e", "trace=%file,%process", "-o", str(log)]
    pytest = [sys.executable, "-m", "pytest", "-p", Path(__file__).stem, "-p", "no:cacheprovider"]
    return [*bwrap_command(folders, checkout), "--", *watch, *pytest, *selection]


def run(selection: list[str]) -> list[Refusal]:
    """Run the selection in the sandbox and read every refused write from its trace."""
    checkout = Path.cwd().resolve()
    env = dict(os.environ)
    env["PYTHONPATH"] = os.pathsep.join(filter(None, [str(Path(__file__).parent), env.get("PYTHONPATH")]))
    with tempfile.TemporaryDirectory(prefix="devorg-readonly-trial-") as scratch:
        log = Path(scratch) / "trace.log"
        subprocess.run(trial_command(selection, log, checkout), env=env, check=False)
        with log.open(encoding="utf-8", errors="replace") as lines:
            return Trace().read(lines)


def main(argv: list[str]) -> int:
    """Run the trial and print one line per refused write, then the count."""
    if not sandbox_available():
        sys.stdout.write("mount sandbox not available\n")
        return NO_SANDBOX
    refusals = run([word for word in argv if word != "--"] or ["tests/"])
    for refusal in refusals:
        sys.stdout.write(refusal.line() + "\n")
    sys.stdout.write(f"refused writes: {len(refusals)}\n")
    return 0


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
