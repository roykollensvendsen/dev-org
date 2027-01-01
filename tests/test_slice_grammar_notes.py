"""A plain note under the acceptance criteria no longer takes ``ready`` away.

On 19 Dec issue #1668 and three others lost ``ready``: the issue check read a
short paragraph under "## Acceptance criteria" as "no acceptance criteria"
(issue #1833). These tests run issue #1668's body of that morning through the
same gate the issue-check workflow runs, and pin that a removal names the line
the grammar could not read.
"""

from __future__ import annotations

import sys
from pathlib import Path
from typing import TYPE_CHECKING

if TYPE_CHECKING:
    import pytest

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "scripts"))

import issue_check_comment as gate

from dev_org.model.slices.slice_parser import parse_body

#: Issue #1668's body as edited at 05.36 UTC on 19 Dec: three numbered
#: criteria, then a plain note before "## Expected files".
BODY_1668 = """## Why

The owner wants to follow code quality in `dev-org top` and see that it only gets better. \
On 18 Dec the owner approved the demo on branch `devorg/quality-tab-demo` \
(`docs/design/tui-demo/quality_demo.py`) as it is. `dev-org quality --json` (issue #1609) \
already measures each module, each layer and the system. This slice is step 3 of epic #1608: \
the tab itself, built to the demo and fed with real data.

Part of epic #1608.

## Acceptance criteria

- [ ] 1. `dev-org top` has a Quality tab whose first view is the demo's Summary: the system \
row, then the layers, each with its grades and the bottleneck line, drawn as `summary()` in \
`docs/design/tui-demo/quality_demo.py` draws it. It reads `dev_org.core.observe.quality.quality.latest()` \
(#1791) and never measures while keys are pressed. The test \
`test_the_quality_tab_summary_draws_system_and_layers` shows it.
- [ ] 2. Pictures of the tab at 80 and 120 columns on main's real data sit next to the \
demo's Summary pictures in the PR, side by side, and every difference is named.
- [ ] 3. Switching to the tab and moving between its rows costs at most 100 ms of CPU per \
key (TUI-17), with the numbers in the PR.

The other views come after this one: Modules #1698, Complexity #1699, Layers #1700, \
Responsibility #1701, Coverage and trend #1702, Hotspots #1731. Earlier attempts are kept \
under `partial/GH-1668/` tags; continue from the newest.

## Expected files

- src/dev_org/entries/tui/quality.py
- src/dev_org/entries/tui/app.py
- tests/test_tui_quality.py
- CHANGELOG.md

## Depends on

- #1791
"""

#: The same body with its second criterion written as a bare bullet.
BROKEN_1668 = BODY_1668.replace("- [ ] 2. Pictures", "- 2. Pictures")


def _gate(monkeypatch: pytest.MonkeyPatch, body: str) -> tuple[set[str], list[str]]:
    """Run the issue-check gate on one body; the labels left and the comments posted."""
    labels = {"type:delivery", "prio:1", "ready"}
    posted: list[str] = []
    monkeypatch.setenv("GH_REPO", "roykollensvendsen/dev-org")
    monkeypatch.setenv("ISSUE_NUMBER", "1668")
    monkeypatch.setenv("ISSUE_BODY", body)
    monkeypatch.setenv("ISSUE_LABELS", ",".join(sorted(labels)))
    monkeypatch.setattr(gate, "list_comments", lambda _repo, _number: [])
    monkeypatch.setattr(gate, "remove_label", lambda _repo, _number, label: labels.discard(label))

    def post(_repo: str, _number: str, text: str) -> int:
        posted.append(text)
        return len(posted)

    monkeypatch.setattr(gate, "post_comment", post)
    assert gate.main() == 0
    return labels, posted


def test_a_note_under_the_criteria_keeps_the_issue_ready(monkeypatch: pytest.MonkeyPatch) -> None:
    parsed = parse_body(BODY_1668)
    assert parsed.faults == ()
    assert [criterion.n for criterion in parsed.criteria] == [1, 2, 3]
    labels, posted = _gate(monkeypatch, BODY_1668)
    assert "ready" in labels
    assert posted == []

    labels, posted = _gate(monkeypatch, BROKEN_1668)
    assert "ready" not in labels
    (comment,) = posted
    assert 'cannot read "- 2. Pictures of the tab' in comment


def test_a_note_between_two_criteria_is_ignored() -> None:
    body = BODY_1668.replace("- [ ] 2.", "A note between them.\n- [ ] 2.")
    assert parse_body(body).faults == ()


def test_a_section_of_prose_alone_names_its_first_line() -> None:
    after = BODY_1668.split("## Acceptance criteria\n\n", maxsplit=1)[1]
    criteria = after.split("\n\nThe other views", maxsplit=1)[0]
    body = BODY_1668.replace(criteria, "It works when it works.")
    (fault,) = parse_body(body).faults
    assert fault.code == "no_criteria"
    assert '"It works when it works."' in fault.words


def test_a_missing_section_keeps_the_plain_words() -> None:
    body = "## Why\n\nNeeded.\n\n## Expected files\n\n- a.py\n\n## Depends on\n\n- nothing\n"
    (fault,) = parse_body(body).faults
    assert fault.words == "no acceptance criteria"
