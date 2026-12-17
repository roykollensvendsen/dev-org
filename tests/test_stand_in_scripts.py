r"""Stand-in shell scripts in tests print with ``printf '%s\n'``, never ``echo``.

Many tests write a small fake script (a stand-in for ``gh``, ``git`` and the
like) and run it through ``/bin/sh``. On the rig and most developer machines
``sh`` is bash, whose ``echo`` prints a backslash escape such as ``\n`` as
the two characters it is. On the CI machines (Ubuntu) ``sh`` is dash, whose
``echo`` turns that same ``\n`` into a real line break. A stand-in that
printed JSON with ``echo`` therefore passed locally and failed in CI
(PR #1343, issue #1351), because the JSON string broke across two lines.

``printf '%s\n' "$text"`` prints its argument unchanged in every shell, so a
stand-in that prints text holding a backslash must use it. This guard reads
every test file and fails on an ``echo`` whose text holds a backslash escape,
naming the file and line, so the difference is caught before CI sees it.
"""

from __future__ import annotations

import ast
import re
from pathlib import Path

TESTS = Path(__file__).resolve().parent

# One shell command starting at `echo`: stop where the next command begins.
_ECHO = re.compile(r"\becho\b([^\n;|&)]*)")
# The escapes dash's echo interprets: \a \b \c \e \f \n \r \t \v \0nnn \\.
_ESCAPE = re.compile(r"\\[abcefnrtv0\\]")


def echo_escapes(source: str, filename: str) -> list[str]:
    r"""Return ``file:line: command`` for each echo printing a backslash escape.

    Only string literals are read, as Python sees them at run time, so a
    script written as ``'echo "a\\nb"'`` is caught while ``'echo hi\n'``
    (a real line break ending the line) is not.
    """
    found: list[str] = []
    for node in ast.walk(ast.parse(source, filename)):
        if not (isinstance(node, ast.Constant) and isinstance(node.value, str)):
            continue
        for match in _ECHO.finditer(node.value):
            if _ESCAPE.search(match.group(1)):
                line = node.lineno + node.value.count("\n", 0, match.start())
                found.append(f"{filename}:{line}: {match.group(0).strip()}")
    return found


def test_the_guard_names_the_file_and_line_of_an_echo_with_an_escape() -> None:
    source = (
        "import pathlib\n"
        "\n"
        "SCRIPT = (\n"
        "    '#!/bin/sh\\n'\n"
        '    \'echo "{\\\\"body\\\\": \\\\"a\\\\\\\\nb\\\\"}"\\n\'\n'
        ")\n"
    )

    found = echo_escapes(source, "tests/test_planted.py")

    assert len(found) == 1
    assert found[0].startswith("tests/test_planted.py:5: echo")


def test_the_guard_leaves_plain_echo_and_printf_alone() -> None:
    source = (
        "SCRIPT = (\n"
        "    '#!/bin/sh\\n'\n"
        "    'echo ok\\n'\n"
        '    \'printf "%s\\\\n" "$body"\\n\'\n'
        "    '[ -f x ] && echo yes || echo no\\n'\n"
        ")\n"
    )

    assert echo_escapes(source, "tests/test_plain.py") == []


def test_no_stand_in_script_prints_a_backslash_escape_with_echo() -> None:
    r"""Fail on any test whose shell script echoes a backslash escape.

    Dash, the ``sh`` on CI, expands ``\n`` inside ``echo``'s text while bash
    does not, so the same stand-in passes here and fails in CI. Print such
    text with ``printf '%s\n' "$text"`` instead.
    """
    found: list[str] = []
    for path in sorted(TESTS.rglob("*.py")):
        if path.resolve() == Path(__file__).resolve():
            continue
        relative = path.relative_to(TESTS.parent).as_posix()
        found.extend(echo_escapes(path.read_text(encoding="utf-8"), relative))

    assert not found, (
        "Stand-in scripts must print with printf '%s\\n', not echo: dash (the "
        "sh on CI) turns a backslash escape inside echo into a real character.\n" + "\n".join(found)
    )
