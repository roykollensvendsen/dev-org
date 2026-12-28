"""The "Today" lines of GEN-R49, GEN-R50, DEL-R65 and DEL-R66 match the CI workflows (issue #5564).

The specification once said the suite runs one test at a time in a fixed
order, while the workflow already ran it split, parallel and shuffled. These
tests keep the four status sentences in step with what the workflows do.
"""

from __future__ import annotations

from pathlib import Path

_ROOT = Path(__file__).resolve().parents[1]
_SPEC = _ROOT / "spec"
_WORKFLOWS = _ROOT / ".github" / "workflows"

_SHARED = (
    "`.github/workflows/checks.yml` splits the suite into groups and runs every"
    " group in parallel and in a shuffled order, and the run prints its seed."
)
_GATE = "Its one required check is green only when every group ran and passed."
_GAP = "Still open: a pull request whose code lies only inside declared modules"
_DAILY = "`.github/workflows/shuffled-order.yml` also runs the whole suite once a day"


def _today(page: str, rule: str) -> str:
    """The "Today" part of one requirement, joined onto one line."""
    text = (_SPEC / page).read_text(encoding="utf-8")
    block = text.split(f"**{rule}**", 1)[1].split("\n\n", 1)[0]
    return " ".join(block.split("Today:", 1)[1].split())


def test_generations_today_lines_say_split_parallel_shuffled_and_seed() -> None:
    """GEN-R49 and GEN-R50 name the workflow and no tool or group count."""
    gen_r49 = _today("generations.md", "GEN-R49")
    gen_r50 = _today("generations.md", "GEN-R50")
    for today in (gen_r49, gen_r50):
        assert today.startswith(_SHARED), today
        assert "one at a time" not in today
        for tool in ("pytest", "xdist", "randomly", "-n auto"):
            assert tool not in today, tool
    assert _GATE in gen_r49
    assert _GAP in gen_r49
    assert _DAILY in gen_r50


def test_delivery_today_lines_match_generations_and_name_the_real_gap() -> None:
    """DEL-R65 and DEL-R66 use the same words, and DEL-R65 drops "being built"."""
    del_r65 = _today("delivery.md", "DEL-R65")
    del_r66 = _today("delivery.md", "DEL-R66")
    assert del_r65.removesuffix(" See DEL-R21 and GEN-R49.") == _today("generations.md", "GEN-R49")
    assert del_r66.removesuffix(" See GEN-R50.") == _today("generations.md", "GEN-R50")
    assert "being built" not in del_r65
    assert "(ADR-DEV-036)" in del_r65


def test_workflows_do_what_the_today_lines_say() -> None:
    """The groups run parallel and shuffled with one seed, and the daily run exists."""
    checks = (_WORKFLOWS / "checks.yml").read_text(encoding="utf-8")
    assert "-n auto -p randomly" in checks
    assert "DEVORG_TEST_SPLITS:" in checks
    assert "DEVORG_TEST_SEED:" in checks
    assert "module-tests:" in checks
    shuffled = (_WORKFLOWS / "shuffled-order.yml").read_text(encoding="utf-8")
    assert "SHUFFLE_SEED:" in shuffled
    assert "schedule:" in shuffled
