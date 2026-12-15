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

``tests/complexity-baseline.json`` records both numbers for every file today.
The real-repository test below compares the live source against that record
and fails when a change raises either number for any file, names the file and
both numbers, and refuses a brand-new file over 800 lines. When a change
lowers a number (a gain), the same test tells the delivery to lower the
baseline to match, so the gain is kept as the new floor. Whole-file
``per-file-ignores`` in ``pyproject.toml`` are not counted: they are a
deliberate, coarse off-switch for a whole file, not a per-line suppression,
and this ratchet targets the per-line kind the delivery can slip in silently.
"""

from __future__ import annotations

import json
import pathlib
import re

#: The repository root: the folder above this test file.
ROOT = pathlib.Path(__file__).parent.parent
#: The application source the ratchet guards; the tests are not part of it.
WAREHOUSE = ROOT / "src" / "dev_org"
#: The file beside this test that records the two numbers per file.
BASELINE = pathlib.Path(__file__).parent / "complexity-baseline.json"
#: The longest a brand-new source file may be before the ratchet stops it.
NEW_FILE_LINE_CAP = 800

#: The complexity rules whose per-line suppression is a "switched-off" limit.
COMPLEXITY_CODES = frozenset({"C901", "PLR0911", "PLR0912", "PLR0913", "PLR0915", "PLR0917"})

#: The marker that switches a rule off for one source line, and the codes after it.
_NOQA_RE = re.compile(r"# noqa:?\s*([^#\n]*)")

#: The problem kinds the comparator reports, with the fix they demand.
_RISE = "rise"  # a number got worse: the delivery is refused
_NEW_OVER = "new-over"  # a brand-new file is over the length cap: refused
_NEW = "new"  # a brand-new file under the cap: record it in the baseline
_FALL = "fall"  # a number got better: lower the baseline to keep the gain
_REMOVED = "removed"  # a file left the source: drop its baseline row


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


def count_switched_off(path: pathlib.Path) -> int:
    """How many switched-off complexity limits a source file carries."""
    count = 0
    for line in path.read_text(encoding="utf-8").splitlines():
        for code in codes_on_line(line):
            if code in COMPLEXITY_CODES:
                count += 1
    return count


def measure_tree(root: pathlib.Path = WAREHOUSE) -> dict[str, tuple[int, int]]:
    """Every source file as relative path -> (line count, switched-off limits).

    The line count is the number of newlines, which is what ``wc -l`` reports
    and what the supervisor's snapshot of the biggest file matched. Files are
    sorted so the baseline is stable across runs.
    """
    measured: dict[str, tuple[int, int]] = {}
    for path in sorted(root.rglob("*.py")):
        relative = path.relative_to(ROOT).as_posix()
        lines = path.read_text(encoding="utf-8").count("\n")
        measured[relative] = (lines, count_switched_off(path))
    return measured


def load_baseline(root: pathlib.Path = BASELINE) -> dict[str, tuple[int, int]]:
    """The recorded measures, read from the JSON file beside this test."""
    raw = json.loads(root.read_text(encoding="utf-8"))
    return {path: (int(entry["lines"]), int(entry["off"])) for path, entry in raw.items()}


def compare(
    current: dict[str, tuple[int, int]],
    baseline: dict[str, tuple[int, int]],
    cap: int = NEW_FILE_LINE_CAP,
) -> list[tuple[str, str, str, tuple[int, int], tuple[int, int]]]:
    """The problems between the live source and the recorded baseline.

    Each problem is a tuple ``(kind, relative path, port, baseline, current)``
    so a caller can name the file and both numbers. ``port`` is ``"lines"`` or
    ``"off"`` for a rise or a fall; an empty string for a whole-file problem.
    """
    problems: list[tuple[str, str, str, tuple[int, int], tuple[int, int]]] = []
    for path, current_pair in current.items():
        if path not in baseline:
            kind = _NEW_OVER if current_pair[0] > cap else _NEW
            problems.append((kind, path, "", (0, 0), current_pair))
            continue
        recorded = baseline[path]
        for port, (now, before) in enumerate(zip(current_pair, recorded, strict=True)):
            if now > before:
                problems.append((_RISE, path, ("lines", "off")[port], recorded, current_pair))
            elif now < before:
                problems.append((_FALL, path, ("lines", "off")[port], recorded, current_pair))
    problems.extend(
        (_REMOVED, path, "", baseline[path], (0, 0)) for path in sorted(set(baseline) - set(current))
    )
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
        elif kind == _NEW:
            lines.append(f"{path} is new; record its lines and off count in the baseline")
        elif kind == _FALL:
            lines.append(
                f"{path} {port} fell from {_port_value(port, before)} to "
                f"{_port_value(port, now)}; lower the baseline to keep the gain"
            )
        elif kind == _REMOVED:
            lines.append(f"{path} is gone; remove its row from the baseline")
    return "\n".join(lines)


def test_a_rise_in_lines_or_switched_off_limits_is_refused() -> None:
    """AC2: a measure that rises above the baseline is a problem the test refuses."""
    baseline = {"a.py": (10, 1), "b.py": (5, 1)}
    current = {"a.py": (11, 1), "b.py": (5, 3)}
    problems = compare(current, baseline)
    rises = [p for p in problems if p[0] == _RISE]
    assert [p[1] for p in rises] == ["a.py", "b.py"]
    assert [p[2] for p in rises] == ["lines", "off"]
    assert "rose" in describe(rises)


def test_a_fall_tells_the_delivery_to_lower_the_baseline() -> None:
    """AC2: a number that falls is reported as a call to lower the baseline.

    A gain is worthless unless it is kept, so the test says to write the lower
    number into the record; the synthetic fall looks exactly like one a
    delivery produces before it updates the baseline.
    """
    baseline = {"a.py": (10, 2)}
    current = {"a.py": (8, 1)}
    falls = [p for p in compare(current, baseline) if p[0] == _FALL]
    assert [p[2] for p in falls] == ["lines", "off"]
    message = describe(falls)
    assert "fell" in message
    assert "lower the baseline" in message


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
    rises = [p for p in compare(current, baseline) if p[0] == _RISE]
    message = describe(rises)
    assert "a.py" in message
    assert "100" in message
    assert "120" in message  # the current and recorded line counts
    assert "3" in message
    assert "5" in message  # the current and recorded switched-off counts


# -- the real repository, against the recorded baseline ----------------------


def test_the_source_stays_at_or_below_the_recorded_baseline() -> None:
    """AC1: the live source is measured and held to the baseline file.

    A change that raises any file's line count or switched-off limit, or adds a
    file over 800 lines, fails and names the file and both numbers; a change
    that lowers a number asks the delivery to lower the baseline so the gain
    is kept. The baseline file equals today's source, so a source that has not
    drifted produces no problems.
    """
    current = measure_tree()
    recorded = load_baseline()
    problems = compare(current, recorded)
    assert not problems, (
        "the source drifted from the recorded baseline; update tests/complexity-baseline.json "
        "to match your change if it only lowered these (a gain to be kept), and undo any "
        "measure that rose:\n" + describe(problems)
    )
