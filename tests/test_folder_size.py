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

ROOT = pathlib.Path(__file__).parent.parent
SRC = ROOT / "src" / "dev_org"
#: Above this many entries a folder is reported, but passes.
WARN_ABOVE = 20
#: Above this many entries a folder fails, unless the allow-list holds it.
FAIL_ABOVE = 30
#: Folders of tests and of saved screen pictures, which nobody scans as part of the map.
NOT_COUNTED = frozenset({"tests", "snapshots"})

#: The source folders longer than 30 entries on 31.12.2026, at that count. A count may fall,
#: never rise; an entry whose folder is gone or back at 30 or under is dropped from the list.
ALLOWED: dict[str, int] = {
    "dev_org": 75,
    "dev_org/agents": 47,
    # Four stats helpers moved here out of the view (issue #6435); a split is owed.
    "dev_org/commands": 137,
    "dev_org/core": 264,
    "dev_org/core/delivery": 53,
    "dev_org/core/flow": 50,
    "dev_org/tui": 46,
}


def _skipped(name: str) -> bool:
    """A cache or hidden entry, which nobody reads in the folder."""
    return name.startswith(".") or name == "__pycache__"


def _counted(name: pathlib.PurePath) -> bool:
    """Whether a folder is part of the map: no cache, hidden, test or snapshot folder on its path."""
    return not any(_skipped(part) or part in NOT_COUNTED for part in name.parts)


def folder_sizes(src: pathlib.Path) -> dict[str, int]:
    """Each source folder under ``src`` and ``src`` itself, named from its parent, by its entries."""
    folders = [src, *(path for path in src.rglob("*") if path.is_dir())]
    sizes = {}
    for folder in folders:
        name = folder.relative_to(src.parent)
        if _counted(name):
            sizes[name.as_posix()] = sum(1 for entry in folder.iterdir() if not _skipped(entry.name))
    return sizes


def too_long(sizes: dict[str, int], allowed: dict[str, int]) -> list[str]:
    """Each folder above the failing limit and above its allowed count."""
    over = {name: count for name, count in sizes.items() if count > FAIL_ABOVE}
    return [
        f"{name}: {count} entries, at most {allowed.get(name, FAIL_ABOVE)}"
        for name, count in sorted(over.items())
        if count > allowed.get(name, FAIL_ABOVE)
    ]


def stale_allowances(sizes: dict[str, int], allowed: dict[str, int]) -> list[str]:
    """Each allow-list entry whose folder is gone or no longer above the failing limit."""
    return sorted(name for name in allowed if sizes.get(name, 0) <= FAIL_ABOVE)


def long_folders(sizes: dict[str, int]) -> list[str]:
    """Each folder above the warning limit, as ``name (count)``."""
    return [f"{name} ({count})" for name, count in sorted(sizes.items()) if count > WARN_ABOVE]


def test_no_folder_grows_past_thirty_entries_or_its_allowed_count() -> None:
    sizes = folder_sizes(SRC)
    over = too_long(sizes, ALLOWED)
    assert not over, "split the folder by what its files do (ADR-DEV-047):\n" + "\n".join(over)
    stale = stale_allowances(sizes, ALLOWED)
    assert not stale, f"no longer above {FAIL_ABOVE}; drop them from ALLOWED: {stale}"
    long = long_folders(sizes)
    if long:
        warnings.warn(f"folders above {WARN_ABOVE} entries: {', '.join(long)}", stacklevel=1)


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
