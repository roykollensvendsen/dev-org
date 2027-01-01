"""A folder you scan on screen stays short: a warning above 20 entries, a failure above 30.

ADR-DEV-047, rule 4 (issue #6342). A name in a list you read once is easy
to recognise, but a list of 264 is not read at all. Every source folder under
``src/dev_org`` is counted, leaving out caches and hidden entries. Test and
snapshot folders are left out as the record measured them: they are no part of
the map, and a count that may only fall there would refuse each new test kept
beside its module. The folders longer than 30 on 31.12.2026 are allowed at
that count, which may only fall: the scripted move of ADR-DEV-047 and the
splits after it bring them down.
"""

from __future__ import annotations

import pathlib
import warnings

from dev_org.core.observe.quality.quality import folder_size
from dev_org.core.observe.quality.quality.folder_size import (
    ALLOWED,
    FAIL_ABOVE,
    WARN_ABOVE,
    folder_sizes,
    long_folders,
    stale_allowances,
    too_long,
)

ROOT = pathlib.Path(__file__).resolve().parents[7]
SRC = ROOT / "src" / "dev_org"


def test_no_folder_grows_past_thirty_entries_or_its_allowed_count() -> None:
    sizes = folder_sizes(SRC)
    over = too_long(sizes, ALLOWED)
    assert not over, "split the folder by what its files do (ADR-DEV-047):\n" + "\n".join(over)
    stale = stale_allowances(sizes, ALLOWED)
    assert not stale, f"no longer above {FAIL_ABOVE}; drop them from ALLOWED: {stale}"
    long = long_folders(sizes)
    if long:
        warnings.warn(f"folders above {WARN_ABOVE} entries: {', '.join(long)}", stacklevel=1)


def test_the_rule_reads_its_counts_from_the_one_source_the_brief_reads() -> None:
    """The counts live in the quality folder, so the test and the delivery brief agree (issue #6593)."""
    assert ALLOWED is folder_size.ALLOWED
    assert folder_sizes.__module__ == "dev_org.core.observe.quality.quality.folder_size"


def _sample(src: pathlib.Path) -> None:
    """Folders of 20, 21, 31 and 35 files, each with a cache, and a long test folder."""
    for folder, count in (("short", 20), ("long", 21), ("full", 31), ("shrunk", 35), ("full/tests", 40)):
        (src / folder / "__pycache__").mkdir(parents=True, exist_ok=True)
        for index in range(count):
            (src / folder / f"m{index}.py").write_text("")


def test_the_folder_size_rule_warns_fails_and_lets_an_allowed_count_fall(tmp_path: pathlib.Path) -> None:
    src = tmp_path / "pkg"
    _sample(src)
    sizes = folder_sizes(src)
    assert sizes["pkg/short"] == 20
    assert sizes["pkg/full"] == 32
    assert "pkg/full/tests" not in sizes
    assert long_folders(sizes) == ["pkg/full (32)", "pkg/long (21)", "pkg/shrunk (35)"]
    assert too_long(sizes, {"pkg/shrunk": 40}) == ["pkg/full: 32 entries, at most 30"]
    assert too_long(sizes, {"pkg/shrunk": 34}) == [
        "pkg/full: 32 entries, at most 30",
        "pkg/shrunk: 35 entries, at most 34",
    ]
    assert stale_allowances(sizes, {"pkg/short": 40, "pkg/gone": 40, "pkg/shrunk": 40}) == [
        "pkg/gone",
        "pkg/short",
    ]


def test_a_folder_left_holding_only_caches_is_not_counted(tmp_path: pathlib.Path) -> None:
    """A checkout keeps a moved module's cache folder; that leftover is no entry anyone reads."""
    src = tmp_path / "pkg"
    (src / "moved" / "inner" / "__pycache__").mkdir(parents=True)
    (src / "moved" / "inner" / "__pycache__" / "old.cpython-314.pyc").write_bytes(b"")
    (src / "kept").mkdir()
    (src / "kept" / "module.py").write_text("", encoding="utf-8")
    (src / "cli.py").write_text("", encoding="utf-8")
    assert folder_sizes(src)["pkg"] == 2


def test_the_folder_size_tests_are_kept_beside_the_quality_module() -> None:
    """The quality module owns these tests, so they sit in its folder, not the shared one (issue #6621)."""
    assert (
        pathlib.Path(__file__).resolve().parent == SRC / "core" / "observe" / "quality" / "quality" / "tests"
    )
    assert not (ROOT / "tests" / "test_folder_size.py").exists()
