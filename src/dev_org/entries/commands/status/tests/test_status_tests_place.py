"""The health and show tests lie with the status commands they test (issue #6261, MOD-R1)."""

from __future__ import annotations

from pathlib import Path

ROOT = Path(__file__).resolve().parents[6]
HERE = Path(__file__).resolve().parent
MOVED = (
    "test_health.py",
    "test_cli_show.py",
    "test_health_facts.py",
    "test_health_one_screen.py",
    "test_health_same_output.py",
)


def test_the_health_and_show_tests_lie_in_the_status_folder_and_nowhere_else() -> None:
    assert [name for name in MOVED if not (HERE / name).is_file()] == []
    elsewhere = sorted(
        path.relative_to(ROOT).as_posix()
        for name in MOVED
        for path in [*(ROOT / "tests").rglob(name), *(ROOT / "src").rglob(name)]
        if path.parent != HERE
    )
    assert elsewhere == []
