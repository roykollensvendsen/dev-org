"""Tests for the check that every collected test ran in one CI group."""

from __future__ import annotations

import importlib.util
import sys
from pathlib import Path
from typing import TYPE_CHECKING

if TYPE_CHECKING:
    import pytest

_PATH = Path(__file__).resolve().parents[1] / "scripts" / "ci_test_count.py"
_SPEC = importlib.util.spec_from_file_location("ci_test_count", _PATH)
assert _SPEC is not None
assert _SPEC.loader is not None
ci_test_count = importlib.util.module_from_spec(_SPEC)
sys.modules["ci_test_count"] = ci_test_count
_SPEC.loader.exec_module(ci_test_count)


def _junit(path: Path, names: list[str]) -> Path:
    cases = "".join(f'<testcase classname="t" name="{n}"/>' for n in names)
    path.write_text(f"<testsuites><testsuite>{cases}</testsuite></testsuites>")
    return path


def test_counts_passed_failed_and_skipped_against_collected(
    tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    one = tmp_path / "a.xml"
    one.write_text(
        '<testsuite><testcase classname="t" name="a"/>'
        '<testcase classname="t" name="b"><failure/></testcase>'
        '<testcase classname="t" name="c"><skipped/></testcase></testsuite>'
    )
    two = _junit(tmp_path / "b.xml", ["d"])
    assert ci_test_count.main(["--collected", "4", str(one), str(two)]) == 0
    assert ci_test_count.main(["--collected", "5", str(one), str(two)]) == 1
    assert "groups ran 4 of 5 collected tests" in capsys.readouterr().err


def test_a_test_in_two_groups_is_named_and_fails(tmp_path: Path, capsys: pytest.CaptureFixture[str]) -> None:
    one = _junit(tmp_path / "a.xml", ["a", "b"])
    two = _junit(tmp_path / "b.xml", ["b"])
    assert ci_test_count.main(["--collected", "3", str(one), str(two)]) == 1
    assert "more than one group: t::b" in capsys.readouterr().err


def test_a_missing_or_broken_file_fails_and_is_named(
    tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    broken = tmp_path / "broken.xml"
    broken.write_text("<testsuite>")
    missing = tmp_path / "missing.xml"
    assert ci_test_count.main(["--collected", "0", str(broken), str(missing)]) == 1
    err = capsys.readouterr().err
    assert "broken.xml" in err
    assert "missing.xml" in err
