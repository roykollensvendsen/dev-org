"""The refill files only drafts the triage would accept (issue #1557)."""

from __future__ import annotations

from dev_org.adapters.agents.refill_source import Drafted, RefillSource, RefillStep
from dev_org.model.backlog.backlog_refill import REFILL_EVENT, Candidate, triage_holds
from dev_org.model.board.board import BoardIssue
from dev_org.model.names.labels import TYPE_EPIC_LABEL


def _body(criteria: int = 2, *, depends: bool = True, files: int = 1) -> str:
    listed = "\n".join(f"- [ ] {n}. It does part {n}." for n in range(1, criteria + 1))
    names = "\n".join(f"- src/part{n}.py" for n in range(files))
    tail = "\n\n## Depends on\n\n- nothing\n" if depends else "\n"
    return f"## Why\n\nx\n\n## Acceptance criteria\n\n{listed}\n\n## Expected files\n\n{names}{tail}"


def _draft(title: str = "A slice", **body: object) -> Candidate:
    return Candidate(epic="100", title=title, body=_body(**body))  # type: ignore[arg-type]


def test_a_draft_with_four_criteria_is_passed_over_with_its_reason() -> None:
    events: list[tuple[str, dict[str, object]]] = []
    filed: list[Candidate] = []
    epic = BoardIssue("100", "An epic", labels=frozenset({TYPE_EPIC_LABEL}), body="")
    four, fine = _draft("Too big", criteria=4), _draft("Just right", criteria=3)

    def file_issue(candidate: Candidate) -> str:
        filed.append(candidate)
        return "201"

    step = RefillStep(
        source=lambda _epics: Drafted((four, fine)),
        file_issue=file_issue,
        emit=lambda name, data: events.append((name, data)),
        lanes=lambda: 1,
    )
    assert step([epic]) == ["201"]
    assert [c.title for c in filed] == ["Just right"]
    [(name, data)] = events
    assert name == REFILL_EVENT
    assert data["passed_over"] == [
        {"epic": "100", "title": "Too big", "why": "the triage would hold it: 4 criteria, at most 3"}
    ]


def test_a_long_title_or_no_depends_list_is_held_too() -> None:
    assert triage_holds(_draft("x" * 61)) == "a title of 61 characters, at most 60"
    assert triage_holds(_draft(depends=False)) == "no Depends on list"
    assert triage_holds(_draft(files=9)) == "9 expected files, at most 8"
    assert triage_holds(_draft("x" * 60, criteria=3, files=8)) is None


def test_the_drafting_prompt_names_the_triage_limits() -> None:
    asked: list[str] = []

    def ask(prompt: str) -> str:
        asked.append(prompt)
        return "[]"

    epic = BoardIssue("100", "An epic", labels=frozenset({TYPE_EPIC_LABEL}), body="")
    RefillSource(ask=ask, module_map=lambda: "", exists_on_main=lambda _path: False)([epic])
    brief = asked[0].lower()
    assert "at most 3 acceptance criteria" in brief
    assert "at most 60 characters" in brief
    assert "at most 8" in brief
    assert '"## depends on"' in brief
    assert "- nothing" in brief
