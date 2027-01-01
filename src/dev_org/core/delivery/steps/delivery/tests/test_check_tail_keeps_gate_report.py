"""A failed check keeps the lines that name what failed, for the engine's hand-back (issue #4713).

On PR #4698 a ruff error reached the engine as its last six lines only: no file,
no line number, no rule. The engine could not fix what it could not see.
"""

from __future__ import annotations

import operator
import subprocess
from typing import TYPE_CHECKING

from dev_org.core.delivery.checks.checks_handback import handback_mandate
from dev_org.core.delivery.steps.delivery.checks import GATE_FAILED, ChecksMixin
from dev_org.entries.commands import check as check_command

if TYPE_CHECKING:
    import pathlib
    from collections.abc import Mapping

#: What ``dev-org check`` printed on PR #4698's last local run, from its gate report on.
RUFF_FAILURE = """\
test workers: 2 (4 cores shared by 2 lane(s))
gate failed: uv run ruff check . && uv run ruff format --check .
E501 Line too long (111 > 110)
   --> src/dev_org/core/observe/flow/flow/same_test_hold.py:213:111
    |
211 |     lines += [
212 |         "",
213 |         f"The groomer takes it back; remove `{HOLD_LABEL}` to retry now.",
    |                                                                         ^
214 |     ]
215 |     return "\\n".join(lines)
    |

Found 1 error.
Using --randomly-seed=138656352
"""


class _Runner(ChecksMixin):
    def __init__(self, root: pathlib.Path, printed: str) -> None:
        self.root = root
        self.printed = printed
        self.verify_budget_s = 60
        self.scratch_root = None

    def check_runner(
        self, command: str, *, cwd: pathlib.Path, env: Mapping[str, str], timeout: float | None
    ) -> subprocess.CompletedProcess[str]:
        del cwd, env, timeout
        return subprocess.CompletedProcess(command, 1, self.printed, "error: the checks failed\n")

    def _active_dir(self) -> pathlib.Path:
        return self.root

    def result(self) -> dict[str, object]:
        return self._run_one_check("uv run dev-org check", {})

    def tail(self) -> list[str]:
        tail = self.result()["tail"]
        assert isinstance(tail, list)
        return [str(line) for line in tail]


def test_a_failed_gate_keeps_its_report_from_the_gate_line_on(tmp_path: pathlib.Path) -> None:
    tail = _Runner(tmp_path, RUFF_FAILURE).tail()
    assert tail[0] == "gate failed: uv run ruff check . && uv run ruff format --check ."
    assert "E501 Line too long (111 > 110)" in tail
    assert "   --> src/dev_org/core/observe/flow/flow/same_test_hold.py:213:111" in tail


def test_the_hand_back_prompt_names_the_file_and_the_rule(tmp_path: pathlib.Path) -> None:
    result = _Runner(tmp_path, RUFF_FAILURE).result()
    prompt = handback_mandate([result])
    assert "same_test_hold.py:213:111" in prompt
    assert "E501" in prompt


def test_the_cut_starts_where_dev_org_check_opens_its_report() -> None:
    failure_text = operator.attrgetter("_failure_text")(check_command)
    report = failure_text("uv run ruff check .", "E501 Line too long", "")
    assert report.startswith(GATE_FAILED)


def test_output_with_no_gate_report_keeps_its_last_six_lines(tmp_path: pathlib.Path) -> None:
    printed = "\n".join(f"line {n}" for n in range(1, 21))
    assert _Runner(tmp_path, printed).tail() == [f"line {n}" for n in range(15, 21)]
