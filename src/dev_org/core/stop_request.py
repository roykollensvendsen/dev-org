"""Who asked the loop to stop: the stop request's author (DEL-R48, LOG-R26).

Every writer of the shared ``loop-stop`` marker builds its one JSON line here,
so each request says who asked: the operator, a test, or the program that
wrote it. The reader turns a marker's text back into that author; a marker
that names nobody reads as ``unknown``, never as the operator.
"""

from __future__ import annotations

import json
import os
from datetime import UTC, datetime
from typing import TYPE_CHECKING

if TYPE_CHECKING:
    from collections.abc import Mapping

#: Who asked, when the operator typed the command.
OPERATOR = "operator"
#: Who asked, when a test wrote the request.
TEST = "test"
#: Who asked, when the request names nobody.
UNKNOWN = "unknown"

#: The commands the operator types to stop the loop.
OPERATOR_COMMANDS = frozenset({"dev-org stop", "dev-org interrupt", "dev-org restart"})

#: The variable pytest sets while a test runs.
_UNDER_TEST_ENV = "PYTEST_CURRENT_TEST"


def asker_for(program: str, env: Mapping[str, str] | None = None) -> str:
    """Who asks when ``program`` writes a stop request: a test, the operator, or the program."""
    environment = os.environ if env is None else env
    if _UNDER_TEST_ENV in environment:
        return TEST
    if program in OPERATOR_COMMANDS:
        return OPERATOR
    return program or UNKNOWN


def request_record(program: str, env: Mapping[str, str] | None = None) -> dict[str, object]:
    """The stop request ``program`` writes: who asked, the program, its process and the time."""
    return {
        "asker": asker_for(program, env),
        "by": program,
        "pid": os.getpid(),
        "at": datetime.now(UTC).isoformat(timespec="seconds"),
    }


def _parsed(text: str) -> dict[str, object]:
    """A marker's JSON object, or an empty one when it holds none."""
    try:
        data = json.loads(text)
    except ValueError:
        return {}
    return data if isinstance(data, dict) else {}


def _text_or_none(value: object) -> str | None:
    """A non-empty string, or None."""
    return value if isinstance(value, str) and value else None


def requester(text: str) -> dict[str, object]:
    """Who asked, read from a marker's text; a marker that names nobody is ``unknown``."""
    data = _parsed(text)
    pid = data.get("pid")
    return {
        "asker": _text_or_none(data.get("asker")) or UNKNOWN,
        "by": _text_or_none(data.get("by")),
        "pid": pid if isinstance(pid, int) else None,
        "at": _text_or_none(data.get("at")),
    }


__all__ = ["OPERATOR", "OPERATOR_COMMANDS", "TEST", "UNKNOWN", "asker_for", "request_record", "requester"]
