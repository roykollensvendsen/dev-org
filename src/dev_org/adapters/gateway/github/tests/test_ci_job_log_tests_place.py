"""The two CI job log tests lie in the GitHub adapter's folder, not the shared one (issue #6184)."""

from __future__ import annotations

from pathlib import Path

from dev_org.entries.commands import tests_owners

HERE = Path(__file__).parent
ROOT = HERE.parents[5]
MOVED = ("test_ci_handback_long_log.py", "test_ci_job_log_redirect.py")
FIXTURE = "ci_job_log_run_51772332503_checks_3_14_2.txt"


def test_the_test_owners_list_neither_ci_job_log_test_in_the_shared_folder() -> None:
    paths = {entry["path"] for entry in tests_owners.report(ROOT)["files"]}
    assert paths, "the owners report read no shared tests; ROOT is wrong"
    assert not paths & {f"tests/{name}" for name in MOVED}
    assert all((HERE / name).is_file() for name in MOVED)
    assert (HERE / "fixtures" / FIXTURE).is_file()


def test_nothing_in_the_shared_folder_names_the_old_paths() -> None:
    old = [*MOVED, FIXTURE]
    naming = [
        path.relative_to(ROOT).as_posix()
        for path in (ROOT / "tests").rglob("*")
        if path.is_file() and path.suffix in {".py", ".md", ".toml", ".txt"} and _names_any(path, old)
    ]
    assert naming == []


def _names_any(path: Path, names: list[str]) -> bool:
    text = path.read_text(encoding="utf-8", errors="replace")
    return any(name in text for name in names)
