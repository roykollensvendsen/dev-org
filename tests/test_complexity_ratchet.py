"""The complexity ratchet: lines and switched-off limits may fall, never rise (t-GH-1022).

A complexity measure that can only go one way, as in Claude Code: a number
that may fall but never rise. The two measures are, for every source file
under ``src/dev_org``, its line count and the number of switched-off
complexity limits in it. A "switched-off" limit is a per-line code-comment
that names one of the five complexity rules on a single line (too many
arguments ``PLR0913``, too complex ``C901``, too many branches ``PLR0912``,
too many returns ``PLR0911``, too many statements ``PLR0915``; ``PLR0917``,
the argument-count split, counts too). On 15 December those comments appeared
138 times (76/23/18/12/9).

Each changed file is compared with itself on the main the branch started
from (``git merge-base HEAD origin/main``), not with one shared record
(t-GH-1044). A shared record had to be edited by every change that shrank a
file, so two pull requests that each passed could break main together, as on
15 December. The test fails when a change raises either number for a file,
names the file and both numbers, and refuses a brand-new file over 800 lines.
A fall is simply kept: the next branch starts from it. Whole-file
``per-file-ignores`` in ``pyproject.toml`` are not counted: they are a
deliberate, coarse off-switch for a whole file, not a per-line suppression.
"""

from __future__ import annotations

import pathlib
import re
import subprocess

import pytest

#: The repository root: the folder above this test file.
ROOT = pathlib.Path(__file__).parent.parent
#: The application source the ratchet guards, relative to the root.
SCOPE = "src/dev_org"
#: The names main may have, tried in order, to find where a branch started.
MAINLINES = ("origin/main", "main")
#: The longest a brand-new source file may be before the ratchet stops it.
NEW_FILE_LINE_CAP = 800

#: The complexity rules whose per-line suppression is a "switched-off" limit.
COMPLEXITY_CODES = frozenset({"C901", "PLR0911", "PLR0912", "PLR0913", "PLR0915", "PLR0917"})

#: The marker that switches a rule off for one source line, and the codes after it.
_NOQA_RE = re.compile(r"# noqa:?\s*([^#\n]*)")

#: The problem kinds the comparator reports.
_RISE = "rise"  # a number got worse: the delivery is refused
_NEW_OVER = "new-over"  # a brand-new file is over the length cap: refused


def codes_on_line(line: str) -> list[str]:
    """The ``# noqa`` codes a single source line names.

    A code list sits between ``# noqa:`` (or ``# noqa``) and the first ``-``
    that starts a human note, split on commas and spaces. A bare ``# noqa``
    with no codes names nothing, so it contributes no complexity code.
    """
    match = _NOQA_RE.search(line)
    if match is None:
        return []
    segment = match.group(1).split("-", 1)[0]
    return [token.strip() for token in re.split(r"[, ]+", segment) if token.strip()]


def count_switched_off(text: str) -> int:
    """How many switched-off complexity limits a source text carries."""
    return sum(1 for line in text.splitlines() for code in codes_on_line(line) if code in COMPLEXITY_CODES)


def measure_text(text: str) -> tuple[int, int]:
    """A source text as (line count, switched-off limits); lines as ``wc -l`` counts."""
    return text.count("\n"), count_switched_off(text)


def _git(root: pathlib.Path, *args: str) -> subprocess.CompletedProcess[str]:
    """Run git in ``root`` and return the finished process, never raising."""
    return subprocess.run(
        ["git", *args],
        cwd=root,
        capture_output=True,
        text=True,
        check=False,
    )


def base_of(root: pathlib.Path, mainline: tuple[str, ...] = MAINLINES) -> str | None:
    """The commit on main the branch started from, or None when none is known."""
    for ref in mainline:
        done = _git(root, "merge-base", "HEAD", ref)
        if done.returncode == 0 and done.stdout.strip():
            return done.stdout.strip()
    return None


def changed_files(root: pathlib.Path, base: str, scope: str = SCOPE) -> list[str]:
    """The source files under ``scope`` that differ from ``base``, new ones included."""
    diffed = _git(root, "diff", "--name-only", base, "--", scope).stdout.split()
    untracked = _git(root, "ls-files", "--others", "--exclude-standard", "--", scope).stdout.split()
    return sorted(
        path for path in set(diffed) | set(untracked) if path.endswith(".py") and (root / path).is_file()
    )


def moved_from(root: pathlib.Path, base: str, scope: str = SCOPE) -> dict[str, str]:
    """Each source file git sees as moved since ``base``, mapped to its old path.

    A file that moved (as ``delivery.py`` into ``delivery/__init__.py``) is
    the same file under a new name, so it is held to its old numbers rather
    than to the cap for a brand-new file.
    """
    # The old path may lie outside ``scope`` (a test that moved in from tests/), so the
    # whole tree is diffed and only the new paths are held to the scope.
    listed = _git(root, "diff", "-M", "--name-status", base).stdout.splitlines()
    moves: dict[str, str] = {}
    for line in listed:
        parts = line.split("\t")
        if len(parts) == 3 and parts[0].startswith("R") and parts[2].startswith(scope + "/"):
            moves[parts[2]] = parts[1]  # status, old path, new path
    return moves


def compare_with_base(
    root: pathlib.Path,
    base: str,
    cap: int = NEW_FILE_LINE_CAP,
    scope: str = SCOPE,
    grow_to: int = NEW_FILE_LINE_CAP,
) -> list[tuple[str, str, str, tuple[int, int], tuple[int, int]]]:
    """The problems of each changed file against the same file on ``base``.

    Each changed file is measured now and as it stood on the main the branch
    started from, so the comparison never depends on what another pull
    request did to a shared record.
    """
    current: dict[str, tuple[int, int]] = {}
    recorded: dict[str, tuple[int, int]] = {}
    moves = moved_from(root, base, scope)
    for path in changed_files(root, base, scope):
        current[path] = measure_text((root / path).read_text(encoding="utf-8"))
        before = _git(root, "show", f"{base}:{moves.get(path, path)}")
        if before.returncode == 0:
            recorded[path] = measure_text(before.stdout)
    return compare(current, recorded, cap, grow_to)


def compare(
    current: dict[str, tuple[int, int]],
    baseline: dict[str, tuple[int, int]],
    cap: int = NEW_FILE_LINE_CAP,
    grow_to: int = NEW_FILE_LINE_CAP,
) -> list[tuple[str, str, str, tuple[int, int], tuple[int, int]]]:
    """The problems between the measured files and their measures on the base.

    A file may gain lines while it stays at or under ``grow_to`` (t-GH-1064):
    refusing every added line made almost every delivery fail, small files
    included. Its switched-off limits may never rise.

    Each problem is a tuple ``(kind, relative path, port, base, current)`` so
    a caller can name the file and both numbers. ``port`` is ``"lines"`` or
    ``"off"`` for a rise; an empty string for a whole-file problem. A fall is
    a gain and needs nothing: the next branch measures against it.
    """
    problems: list[tuple[str, str, str, tuple[int, int], tuple[int, int]]] = []
    for path, current_pair in current.items():
        if path not in baseline:
            if current_pair[0] > cap:
                problems.append((_NEW_OVER, path, "", (0, 0), current_pair))
            continue
        recorded = baseline[path]
        for port, (now, before) in enumerate(zip(current_pair, recorded, strict=True)):
            if now > before and not (port == 0 and now <= grow_to):
                problems.append((_RISE, path, ("lines", "off")[port], recorded, current_pair))
    return problems


def _port_value(port: str, pair: tuple[int, int]) -> int:
    """The lines or the switched-off count out of a ``(lines, off)`` pair."""
    return pair[0] if port == "lines" else pair[1]


def describe(problems: list[tuple[str, str, str, tuple[int, int], tuple[int, int]]]) -> str:
    """One human line per problem, naming the file and both numbers."""
    lines: list[str] = []
    for kind, path, port, before, now in problems:
        if kind == _RISE:
            lines.append(
                f"{path} {port} rose from {_port_value(port, before)} to "
                f"{_port_value(port, now)} (lines {before[0]}->{now[0]}, off "
                f"{before[1]}->{now[1]}); a delivery may not raise a measure"
            )
        elif kind == _NEW_OVER:
            lines.append(
                f"{path} is new and has {now[0]} lines, more than the {NEW_FILE_LINE_CAP} cap; split it"
            )
    return "\n".join(lines)


def test_a_rise_in_lines_or_switched_off_limits_is_refused() -> None:
    """AC2: a measure that rises above the baseline is a problem the test refuses."""
    baseline = {"a.py": (10, 1), "b.py": (5, 1)}
    current = {"a.py": (11, 1), "b.py": (5, 3)}
    problems = compare(current, baseline, grow_to=0)
    rises = [p for p in problems if p[0] == _RISE]
    assert [p[1] for p in rises] == ["a.py", "b.py"]
    assert [p[2] for p in rises] == ["lines", "off"]
    assert "rose" in describe(rises)


def test_a_new_file_over_the_length_cap_is_refused() -> None:
    """AC2: a brand-new file over the cap is refused, and names its line count."""
    baseline = {"a.py": (10, 0)}
    over = {"a.py": (10, 0), "brand_new.py": (13, 2), "ok.py": (801, 0)}
    new_over = [p for p in compare(over, baseline) if p[0] == _NEW_OVER]
    assert [p[1] for p in new_over] == ["ok.py"]
    message = describe(new_over)
    assert "is new" in message
    assert "801" in message


def test_a_refusal_names_the_file_and_both_numbers() -> None:
    """AC1: the message that stops a delivery names the file and both numbers."""
    baseline = {"a.py": (100, 3)}
    current = {"a.py": (120, 5)}
    rises = [p for p in compare(current, baseline, grow_to=0) if p[0] == _RISE]
    message = describe(rises)
    assert "a.py" in message
    assert "100" in message
    assert "120" in message  # the current and recorded line counts
    assert "3" in message
    assert "5" in message  # the current and recorded switched-off counts


# -- two branches in a throwaway repository ----------------------------------


def _commit(repo: pathlib.Path, files: dict[str, str], message: str) -> None:
    for name, text in files.items():
        path = repo / name
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(text, encoding="utf-8")
    _git(repo, "add", "-A")
    _git(repo, "-c", "user.name=t", "-c", "user.email=t@t", "commit", "-qm", message, "--no-verify")


def _lines(count: int, off: int = 0) -> str:
    plain = [f"x{i} = {i}\n" for i in range(count - off)]
    noqa = [f"def f{i}(): ...  # noqa: C901\n" for i in range(off)]
    return "".join(plain + noqa)


@pytest.fixture
def repo(tmp_path: pathlib.Path) -> pathlib.Path:
    """A repository whose main holds two source files, a.py and b.py."""
    _git(tmp_path, "init", "-q", "-b", "main")
    _commit(tmp_path, {f"{SCOPE}/a.py": _lines(10), f"{SCOPE}/b.py": _lines(10)}, "start")
    return tmp_path


def _branch(repo: pathlib.Path, name: str, files: dict[str, str], grow_to: int = 0) -> list[tuple[str, ...]]:
    """Make a branch from main with ``files`` and return its ratchet problems."""
    _git(repo, "checkout", "-q", "main")
    _git(repo, "checkout", "-q", "-b", name)
    _commit(repo, files, name)
    base = base_of(repo, ("main",))
    assert base is not None
    return [problem[:3] for problem in compare_with_base(repo, base, grow_to=grow_to)]


def _merge(repo: pathlib.Path, branch: str) -> None:
    _git(repo, "-c", "user.name=t", "-c", "user.email=t@t", "merge", "-q", "--no-edit", branch)


def test_two_branches_that_shrink_different_files_never_break_each_other(repo: pathlib.Path) -> None:
    """AC2: each branch shrinks a different file; both pass alone and merged."""
    assert _branch(repo, "shrink-a", {f"{SCOPE}/a.py": _lines(5)}) == []
    assert _branch(repo, "shrink-b", {f"{SCOPE}/b.py": _lines(6)}) == []
    _git(repo, "checkout", "-q", "main")
    _merge(repo, "shrink-a")
    _merge(repo, "shrink-b")
    assert _git(repo, "status", "--porcelain").stdout == ""  # no shared file to collide in
    _git(repo, "checkout", "-q", "-b", "after")
    _commit(repo, {f"{SCOPE}/a.py": _lines(5) + "y = 1\n"}, "grow a past its new floor")
    base = base_of(repo, ("main",))
    assert base is not None
    assert [p[:3] for p in compare_with_base(repo, base, grow_to=0)] == [(_RISE, f"{SCOPE}/a.py", "lines")]


def test_a_branch_that_grows_a_file_is_refused_while_the_other_shrinks(repo: pathlib.Path) -> None:
    """AC2: one branch grows a.py and is refused; the other shrinks b.py and passes."""
    grown = _branch(repo, "grow-a", {f"{SCOPE}/a.py": _lines(12, off=1)})
    assert grown == [(_RISE, f"{SCOPE}/a.py", "lines"), (_RISE, f"{SCOPE}/a.py", "off")]
    assert _branch(repo, "shrink-b", {f"{SCOPE}/b.py": _lines(4)}) == []


def test_a_brand_new_file_is_held_to_the_length_cap(repo: pathlib.Path) -> None:
    """AC2: a new file has no base to compare with, so only the cap applies."""
    problems = _branch(repo, "new", {f"{SCOPE}/c.py": _lines(NEW_FILE_LINE_CAP + 1)})
    assert problems == [(_NEW_OVER, f"{SCOPE}/c.py", "")]


# -- the real repository, against the main it started from -------------------


def test_a_moved_file_is_held_to_its_old_numbers_not_the_new_file_cap(repo: pathlib.Path) -> None:
    """A file moved into a folder keeps its old measure, so it may shrink there."""
    _commit(repo, {f"{SCOPE}/big.py": _lines(NEW_FILE_LINE_CAP + 100)}, "big")
    _git(repo, "checkout", "-q", "-b", "move")
    (repo / f"{SCOPE}/big").mkdir()
    _git(repo, "mv", f"{SCOPE}/big.py", f"{SCOPE}/big/__init__.py")
    _commit(repo, {f"{SCOPE}/big/__init__.py": _lines(NEW_FILE_LINE_CAP + 50)}, "move")
    assert compare_with_base(repo, "main") == []
    _commit(repo, {f"{SCOPE}/big/__init__.py": _lines(NEW_FILE_LINE_CAP + 101)}, "grow")
    assert [p[:3] for p in compare_with_base(repo, "main")] == [(_RISE, f"{SCOPE}/big/__init__.py", "lines")]


def test_the_changed_source_stays_at_or_below_the_main_it_started_from() -> None:
    """AC2: every changed source file is held to its measure on the branch's base.

    A change that raises any file's line count or switched-off limit, or adds a
    file over 800 lines, fails and names the file and both numbers. Without a
    main to compare with (a checkout with no history), there is nothing to
    measure against, so the test is skipped rather than guessed.
    """
    base = base_of(ROOT)
    if base is None:
        pytest.skip("no main to find the branch's base; fetch main to run the ratchet")
    if _git(ROOT, "cat-file", "-e", f"{base}:{SCOPE}/foundation").returncode != 0:
        pytest.skip(
            "the base main predates the layer-folder move (ADR-DEV-047): its files cannot be compared"
            " path by path with the moved ones, so the ratchet skips this once"
        )
    problems = compare_with_base(ROOT, base)
    assert not problems, "a change raised a measure above the main it started from; undo it:\n" + describe(
        problems
    )


def test_a_file_may_grow_up_to_the_cap_but_not_past_it() -> None:
    """t-GH-1064: a small file may gain lines; a file past the cap may not grow."""
    baseline = {"small.py": (24, 0), "large.py": (900, 0), "edge.py": (790, 0)}
    current = {"small.py": (36, 0), "large.py": (901, 0), "edge.py": (801, 0)}
    rises = [p[1] for p in compare(current, baseline) if p[0] == _RISE]
    assert rises == ["large.py", "edge.py"]


def test_switched_off_limits_never_rise_even_in_a_small_file() -> None:
    """t-GH-1064: room to grow is in lines only, never in switched-off limits."""
    rises = [p[2] for p in compare({"a.py": (20, 1)}, {"a.py": (20, 0)}) if p[0] == _RISE]
    assert rises == ["off"]
