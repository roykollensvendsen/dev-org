"""The measured test times cover most of the suite's files (issue #2633).

CI splits the suite into groups of like length from the times recorded in
``.test_durations``. A test without a recorded time is assumed to take the
average, so a file left behind by the suite gives uneven groups, and every
pull request waits for the slowest one. On 21 December 394 of 606 test files
had no recorded time, and nothing had said so.

The limit is generous on purpose: a delivery that adds a few test files must
never fail here, only a file that has fallen far behind.
"""

from __future__ import annotations

import json
import tomllib
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
LIMIT_SHARE = 0.25
REFRESH_COMMAND = "uv run pytest --store-durations --durations-path .test_durations"


def suite_files(root: Path) -> list[str]:
    """The test files pytest collects by default, as paths from ``root``."""
    settings = tomllib.loads((root / "pyproject.toml").read_text(encoding="utf-8"))
    folders = settings["tool"]["pytest"]["ini_options"]["testpaths"]
    found = {path for folder in folders for path in (root / folder).rglob("test_*.py")}
    return sorted(path.relative_to(root).as_posix() for path in found)


def unmeasured_files(root: Path) -> list[str]:
    """The suite's test files with no recorded time for any of their tests."""
    durations = json.loads((root / ".test_durations").read_text(encoding="utf-8"))
    measured = {name.split("::", 1)[0] for name in durations}
    return [name for name in suite_files(root) if name not in measured]


def stale_message(root: Path) -> str | None:
    """Say how far the recorded times have fallen behind, or None within the limit."""
    total = len(suite_files(root))
    missing = len(unmeasured_files(root))
    if missing <= LIMIT_SHARE * total:
        return None
    return (
        f"{missing} of {total} test files ({missing / total:.1%}) have no measured time in "
        f".test_durations, over the limit of {LIMIT_SHARE:.0%}, so CI's test groups come out "
        f"uneven; measure the suite again and commit the file: {REFRESH_COMMAND}"
    )


def _made_up_suite(root: Path, measured: int) -> Path:
    """A suite of 20 test files in two folders, ``measured`` of them with a time."""
    (root / "pyproject.toml").write_text(
        '[tool.pytest.ini_options]\ntestpaths = ["tests", "src/view/tests"]\n', encoding="utf-8"
    )
    names = [f"{folder}/test_m{n}.py" for folder in ("tests", "src/view/tests") for n in range(10)]
    for name in names:
        path = root / name
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text("def test_a():\n    pass\n", encoding="utf-8")
    durations = {f"{name}::test_a": 0.1 for name in names[:measured]}
    # A time for a file since removed must not count as cover.
    durations["tests/test_removed.py::test_a"] = 0.1
    (root / ".test_durations").write_text(json.dumps(durations), encoding="utf-8")
    return root


def test_the_recorded_times_cover_the_suite() -> None:
    assert len(suite_files(ROOT)) > 1
    message = stale_message(ROOT)
    assert message is None, message


def test_the_limit_is_shown_on_a_made_up_file_on_each_side(tmp_path: Path) -> None:
    """A quarter missing passes; one file more fails with the share and the command."""
    at_limit = tmp_path / "at_limit"
    over_limit = tmp_path / "over_limit"
    at_limit.mkdir()
    over_limit.mkdir()
    assert stale_message(_made_up_suite(at_limit, measured=15)) is None
    message = stale_message(_made_up_suite(over_limit, measured=14))
    assert message is not None
    assert "6 of 20 test files (30.0%)" in message
    assert REFRESH_COMMAND in message


def test_the_message_names_the_command_the_guide_gives() -> None:
    guide = (ROOT / "CONTRIBUTING.md").read_text(encoding="utf-8")
    assert REFRESH_COMMAND in guide.splitlines()
