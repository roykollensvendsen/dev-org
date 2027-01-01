"""`dev-org spec-check --file` names a limit that holds no number (issue #5282)."""

from __future__ import annotations

import json
from typing import TYPE_CHECKING

from dev_org import cli
from dev_org.core.plan.spec import spec_structure

if TYPE_CHECKING:
    from pathlib import Path

    import pytest

#: A whole requirement with its example, so each test adds only its limits.
WHOLE = "**R1.** Anyone can take a tool.\n\n**E1 (R1).** Given a spade, then it is taken.\n\n"
#: Three limits on lines 5, 7 and 9: the third states nothing a test can check.
LIMITS = (
    "**L1.** The overview opens within 2 seconds.\n\n"
    "**L2.** It costs at most 50 kroner a month.\n\n"
    "**L3.** Everything works without internet.\n"
)


def _run(tmp_path: Path, capsys: pytest.CaptureFixture[str], text: str, *extra: str) -> tuple[int, str]:
    """Run the command on the text: its exit code and what it printed."""
    path = tmp_path / "spec.md"
    path.write_text(text, encoding="utf-8")
    code = cli.main(["spec-check", "--file", str(path), *extra])
    return code, capsys.readouterr().out


def test_a_limit_without_a_number_is_named_and_exits_1(
    tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    code, out = _run(tmp_path, capsys, WHOLE + LIMITS)
    assert code == 1
    assert out.splitlines() == ["line 9: L3 has no number"]


def test_limits_that_all_hold_a_number_give_no_hole_and_exit_0(
    tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    text = WHOLE + LIMITS.replace("without internet.", "without internet for 7 days.")
    code, out = _run(tmp_path, capsys, text)
    assert (code, out.splitlines()) == (0, ["the specification has no holes"])


def test_json_lists_a_limit_without_a_number_under_its_own_code(
    tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    code, out = _run(tmp_path, capsys, WHOLE + LIMITS, "--json")
    document = json.loads(out)
    assert code == 1
    assert document["limits_without_number"] == [{"id": "L3", "line": 9}]
    assert document["count"] == 1


def test_a_number_may_wrap_to_the_next_line() -> None:
    assert spec_structure.find(WHOLE + "**L1.** The overview opens within\n2 seconds.\n").count == 0


def test_a_heading_number_after_the_limit_does_not_count() -> None:
    holes = spec_structure.find(WHOLE + "**L1.** It is fast.\n\n## 4. Decisions\n")
    assert holes.no_number == (("L1", 5),)


def test_a_dropped_limit_needs_no_number() -> None:
    assert spec_structure.find(WHOLE + "**L1 (dropped).** Nobody needed it.\n").count == 0
