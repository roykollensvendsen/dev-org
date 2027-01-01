"""The split proposal's tests lie in the split folder, not the shared one (issue #6078)."""

from __future__ import annotations

from pathlib import Path

HERE = Path(__file__).parent
ROOT = HERE.parents[6]
MOVED = (
    "test_split_proposal.py",
    "test_split_proposal_rules.py",
    "test_split_render_fields.py",
    "test_split_carry_steps.py",
    "test_split_rewrite.py",
    "test_split_guide.py",
    "test_split_module_uses.py",
)
#: The bounded proposal test reads the board loop, so it lies with the flow tests.
BOUNDED = HERE.parents[3] / "observe" / "flow" / "flow" / "tests" / "test_split_proposal_bounded.py"
#: A test in the shared folder whose name starts so belongs in this folder.
PREFIXES = ("test_split_proposal", "test_split_render", "test_split_carry")


def back_in_shared(shared: Path) -> list[str]:
    """The test files in the shared folder that belong in the split folder."""
    names = [path.name for path in shared.glob("test_split_*.py")]
    return sorted(name for name in names if name.startswith(PREFIXES) or name in MOVED)


def test_no_split_proposal_test_is_back_in_the_shared_folder() -> None:
    back = back_in_shared(ROOT / "tests")
    assert back == [], f"move these into {HERE.relative_to(ROOT)}: {back}"
    assert [name for name in MOVED if not (HERE / name).is_file()] == []
    assert BOUNDED.is_file()


def test_a_returned_split_test_is_named(tmp_path: Path) -> None:
    for name in ("test_split_render_more.py", "test_split_rewrite.py", "test_split_flags.py"):
        (tmp_path / name).write_text("")
    assert back_in_shared(tmp_path) == ["test_split_render_more.py", "test_split_rewrite.py"]
