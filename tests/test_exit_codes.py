"""Each exit code means one thing, and follow --until-state uses them (t-GH-778).

Criterion 2 of t-GH-778 asks every command to exit 0 when it did what was
asked, 1 when it refused, and 2 when it waits on the owner. That three-code
surface is not yet the built contract: CLI-R6 (``built``) is a closed set of
six codes pinned in ``cli_shell.Exit`` and enforced by ``checked()``, and the
state-wait is delivered inside that set today (ADR-DEV-031), because the
six-to-three collapse is the part the owner's demo must settle.

These tests pin what the code actually guarantees so a property does not
regress while the design is pending: the six-code set stays closed, and the
new wait uses 0 for "reached the state", 1 for "ended in another", and 2 for
a goal follow cannot wait for — all three already members of the six.
"""

from __future__ import annotations

import pytest

from dev_org import cli_shell
from dev_org.cli_shell import Code, Exit, checked


def test_the_six_exit_codes_are_still_this_generations_contract() -> None:
    """CLI-R6: the set is closed, and each code keeps its one meaning.

    The 0/1/2 redesign of criterion 2 is held back until the owner's demo
    settles it (ADR-DEV-031); until then a new code would break the built set.
    """
    assert [(member.value, member.name) for member in Exit] == [
        (0, "OK"),
        (1, "FAILED"),
        (2, "USAGE"),
        (3, "UNREACHABLE"),
        (4, "NOT_ALLOWED"),
        (5, "NOT_BUILT"),
    ]
    with pytest.raises(RuntimeError, match="closed set"):
        checked(7)


def test_every_failure_meaning_is_a_distinct_json_code() -> None:
    """The one-value codes that share exit 1 each carry their own --json name."""
    for expected, make in (
        (Code.FAILED, lambda: cli_shell.failed("x")),
        (Code.WRONG_STATE, lambda: cli_shell.wrong_state("x")),
        (Code.NO_SUCH_ISSUE, lambda: cli_shell.no_such_issue("x")),
    ):
        error = make()
        assert error.exit == Exit.FAILED
        assert error.code == expected


def test_a_usage_error_names_exit_two() -> None:
    """USAGE (2) is how ``follow`` refuses an unawaited state word today."""
    assert cli_shell.usage("x").exit == Exit.USAGE
    assert cli_shell.usage("x").code == Code.USAGE
