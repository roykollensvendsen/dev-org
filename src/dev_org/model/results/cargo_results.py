"""A Rust project's test results, read from the text ``cargo test`` prints (issue #3171).

The delivery ties each acceptance criterion to a passed test in the checks'
results. pytest writes those to ``.devorg/junit.xml``; ``cargo test`` writes
no such file, only lines like ``test tests::adds ... ok``. The checks keep
what a cargo command printed in ``.devorg/cargo-test.txt``, and this module
reads it into the same name-to-result map the JUnit reader gives.
"""

from __future__ import annotations

import re
from typing import TYPE_CHECKING

from dev_org.model.results.junit_results import SKIPPED_PREFIX

if TYPE_CHECKING:
    import pathlib

#: Where the checks keep the text a cargo command printed, in the work folder.
CARGO_OUTPUT = ".devorg/cargo-test.txt"

#: One test's result line: ``test <path> ... ok``, ``FAILED`` or ``ignored[, reason]``.
_RESULT_LINE = re.compile(
    r"^test (?P<name>\S.*?) \.\.\. (?P<outcome>ok|FAILED|ignored)(?:, (?P<reason>.*))?$"
)


def _result(outcome: str, reason: str | None) -> str:
    """A cargo outcome in the JUnit reader's words: passed, failed or ``skipped: <reason>``."""
    if outcome == "ok":
        return "passed"
    if outcome == "FAILED":
        return "failed"
    return f"{SKIPPED_PREFIX} {(reason or '').strip() or 'ignored'}"


def results_from_output(text: str) -> dict[str, str]:
    """Each test's result under its full cargo path and its bare name.

    A failure already recorded stands over a later run of the same name,
    as in the JUnit reader.
    """
    results: dict[str, str] = {}
    for line in text.splitlines():
        found = _RESULT_LINE.match(line.strip())
        if found is None:
            continue
        name = found.group("name")
        result = _result(found.group("outcome"), found.group("reason"))
        for key in dict.fromkeys((name, name.rsplit("::", 1)[-1])):
            if results.get(key) != "failed":
                results[key] = result
    return results


def is_rust_project(folder: pathlib.Path) -> bool:
    """Whether ``folder`` holds a Rust project: a ``Cargo.toml`` at its root and no ``pyproject.toml``.

    The one place the project's language is chosen (issue #3205): the engine's
    brief and the evidence reader both ask it.
    """
    return (folder / "Cargo.toml").is_file() and not (folder / "pyproject.toml").is_file()


def is_crate_checkout(folder: pathlib.Path) -> bool:
    """Whether ``folder``'s quality is measured as Rust: a Rust project that holds no dev-org source.

    The quality command and the Quality tab both ask it (issue #3213).
    """
    return is_rust_project(folder) and not (folder / "src" / "dev_org").is_dir()


def read_cargo_results(work_dir: pathlib.Path) -> dict[str, str] | None:
    """Each test's result from the cargo output the checks kept, or None when there is none."""
    try:
        text = (work_dir / CARGO_OUTPUT).read_text(encoding="utf-8")
    except OSError:
        return None
    return results_from_output(text) or None


def runs_cargo(command: str) -> bool:
    """Whether a check command runs cargo, so its printed text holds test results."""
    return re.search(r"(^|[\s;&|/])cargo\s", command) is not None


def forget_cargo_output(work_dir: pathlib.Path) -> None:
    """Remove the cargo output an earlier run of the checks kept."""
    (work_dir / CARGO_OUTPUT).unlink(missing_ok=True)


def keep_cargo_output(work_dir: pathlib.Path, command: str, printed: str) -> None:
    """Add what a cargo check printed to the kept output; other commands are left out."""
    if not runs_cargo(command):
        return
    path = work_dir / CARGO_OUTPUT
    path.parent.mkdir(parents=True, exist_ok=True)
    with path.open("a", encoding="utf-8") as kept:
        kept.write(printed if printed.endswith("\n") else f"{printed}\n")
