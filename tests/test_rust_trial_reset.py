"""The Rust trial reset prints its plan and only acts on --apply (issue #3226)."""

from __future__ import annotations

import dataclasses
import pathlib
import re
import sys
from typing import TYPE_CHECKING

import pytest

sys.path.insert(0, str(pathlib.Path(__file__).parent.parent / "scripts"))

import rust_trial_reset as reset

if TYPE_CHECKING:
    from collections.abc import Sequence

REPO = reset.TRIAL_REPO


class FakeRunner:
    """Answers the read-only `gh` queries and records every command."""

    def __init__(self) -> None:
        self.calls: list[list[str]] = []
        self._next_issue = 100

    def __call__(self, argv: Sequence[str]) -> str:
        argv = list(argv)
        self.calls.append(argv)
        return self._answer(argv)

    def _answer(self, argv: list[str]) -> str:
        joined = " ".join(argv)
        if argv[:3] == ["gh", "pr", "list"]:
            return "7\n9\n"
        if joined.startswith("gh api --paginate"):
            return "main\nslice-1\nslice-2\n"
        if argv[:3] == ["gh", "issue", "list"]:
            return "4\tCount the words on standard input\n5\tSomething else\n"
        if argv[:3] == ["gh", "issue", "create"]:
            self._next_issue += 1
            return f"https://github.com/{REPO}/issues/{self._next_issue}\n"
        if "/commits/" in joined:
            return "abc123\n"
        return ""

    def changes(self) -> list[list[str]]:
        return [c for c in self.calls if _changes(c)]


def _changes(argv: list[str]) -> bool:
    if argv[:2] == ["gh", "api"]:
        return "-X" in argv
    return argv[:3] in (["gh", "pr", "close"], ["gh", "issue", "close"], ["gh", "issue", "create"])


def _note_bodies() -> dict[str, str]:
    text = reset.NOTE.read_text(encoding="utf-8")
    blocks = re.split(r"^### ", text, flags=re.MULTILINE)[1:]
    found = {}
    for block in blocks:
        head, _, rest = block.partition("\n")
        if head.startswith("Slice "):
            found[head.split(": ", 1)[1]] = rest.split("```markdown\n", 1)[1].split("\n```", 1)[0]
    return found


def test_the_default_run_prints_the_plan_in_order_and_changes_nothing(
    capsys: pytest.CaptureFixture[str],
) -> None:
    fake = FakeRunner()
    assert reset.main([], run=fake) == 0
    out = capsys.readouterr().out
    marks = [
        "PR #7",
        "PR #9",
        "slice-1",
        "slice-2",
        "start to main",
        "close issue #4",
        "open Slice 1",
        "open Slice 4",
    ]
    positions = [out.index(m) for m in marks]
    assert positions == sorted(positions)
    assert "   - main" not in out
    assert fake.changes() == []
    assert "Nothing changed" in out


def test_apply_closes_deletes_pushes_start_and_reopens_the_slices() -> None:
    fake = FakeRunner()
    assert reset.main(["--apply"], run=fake) == 0
    changes = [" ".join(c) for c in fake.changes()]
    assert changes[0] == f"gh pr close 7 --repo {REPO}"
    assert f"gh api -X DELETE repos/{REPO}/git/refs/heads/slice-2" in changes
    assert f"gh api -X PATCH repos/{REPO}/git/refs/heads/main -f sha=abc123 -F force=true" in changes
    assert f"gh issue close 4 --repo {REPO}" in changes
    assert sum(c.startswith("gh issue create") for c in changes) == 4
    assert not any("refs/heads/main" in c and "DELETE" in c for c in changes)


def _field(argv: list[str], key: str) -> list[str]:
    return [a.split("=", 1)[1] for a in argv if a.startswith(f"{key}=")]


def test_apply_commits_the_notes_module_rules_on_top_of_start() -> None:
    """The reset writes each `module.toml` block of the note onto main (issue #3179)."""
    fake = FakeRunner()
    assert reset.main(["--apply"], run=fake) == 0
    (tree,) = [c for c in fake.calls if f"repos/{REPO}/git/trees" in c]
    files = dict(zip(_field(tree, "tree[][path]"), _field(tree, "tree[][content]"), strict=True))
    assert files == reset.parse_module_files(reset.NOTE.read_text(encoding="utf-8"))
    assert sorted(files) == ["src/args/module.toml", "src/count/module.toml", "src/module.toml"]
    assert 'name = "tally.count"' in files["src/count/module.toml"]
    (commit,) = [c for c in fake.calls if f"repos/{REPO}/git/commits" in c]
    assert _field(commit, "parents[]") == ["abc123"]
    moves = [c for c in fake.changes() if c[3] == "PATCH"]
    assert [m[-1] for m in moves] == ["force=true", "sha="]


def test_another_repository_is_refused_with_its_name(capsys: pytest.CaptureFixture[str]) -> None:
    fake = FakeRunner()
    assert reset.main(["--repo", "roykollensvendsen/dev-org", "--apply"], run=fake) == 2
    err = capsys.readouterr().err
    assert err.strip() == (f"refusing to reset roykollensvendsen/dev-org: only {REPO} may be reset")
    assert fake.calls == []


def test_a_push_to_main_from_anything_but_start_is_refused() -> None:
    fake = FakeRunner()
    plan = reset.build_plan(REPO, reset.parse_slices(reset.NOTE.read_text()), fake)
    bad = dataclasses.replace(plan, push_source="slice-1")
    with pytest.raises(reset.ResetRefusedError) as err:
        reset.apply(bad, fake)
    assert str(err.value) == ("refusing to push slice-1 to main: only the tag start may be pushed there")
    assert fake.changes() == []


def test_the_opened_slice_bodies_are_the_note_blocks() -> None:
    fake = FakeRunner()
    reset.main(["--apply"], run=fake)
    opened = {
        c[c.index("--title") + 1]: c[c.index("--body") + 1]
        for c in fake.calls
        if c[:3] == ["gh", "issue", "create"]
    }
    note = _note_bodies()
    assert set(opened) == set(note)
    assert len(note) == 4
    numbers = {1: 101, 2: 102, 3: 103}
    for title, body in note.items():
        assert opened[title] == re.sub(r"Slice (\d)", lambda m: f"#{numbers[int(m[1])]}", body)
