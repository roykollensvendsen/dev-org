"""Every rule a split proposal must meet refuses on its own, by name.

``validate_proposal`` checks a proposal against BOARD-R29 one named rule at
a time (issue #2218). These tests break one rule each, on an otherwise
valid proposal, and read the rule's name back from the refusal, so a
failed carry-out points at the one rule that stopped it.
"""

from __future__ import annotations

from dataclasses import replace

import pytest

from dev_org.core.split import SplitError, SplitPart, SplitProposal
from dev_org.core.split.proposal import PROPOSAL_RULES, validate_proposal

ISSUE = 16

_FIRST = SplitPart(part=1, criteria=(1, 2), title="The first whole part")
_SECOND = SplitPart(part=2, criteria=(3, 4), title="The second part")
VALID = SplitProposal(kind="split", parts=(_FIRST, _SECOND))


def _parts(first: SplitPart = _FIRST, second: SplitPart = _SECOND) -> SplitProposal:
    return replace(VALID, parts=(first, second))


#: One broken proposal per rule, with the arguments the check is given.
CASES: dict[str, tuple[SplitProposal, dict[str, object]]] = {
    "known-kind": (replace(VALID, kind="merge"), {}),
    "finish-keeps-issue": (replace(VALID, kind="finish"), {}),
    "part-count": (replace(VALID, parts=(_FIRST,)), {"total_criteria": 2}),
    "part-numbers": (_parts(second=replace(_SECOND, part=3)), {}),
    "criteria-per-part": (_parts(replace(_FIRST, criteria=(1,)), replace(_SECOND, criteria=(2, 3, 4))), {}),
    "own-issue": (_parts(replace(_FIRST, issue=99)), {}),
    "new-slice-title": (_parts(second=replace(_SECOND, title=None)), {}),
    "title-length": (_parts(second=replace(_SECOND, title="x" * 61)), {}),
    "expected-files": (
        _parts(second=replace(_SECOND, expected_files=tuple(f"f{n}.py" for n in range(9)))),
        {},
    ),
    "builds-on-issue": (_parts(replace(_FIRST, issue=ISSUE), replace(_SECOND, depends_on_parts=(1,))), {}),
    "kept-not-dependent": (_parts(replace(_FIRST, issue=ISSUE, depends_on=(ISSUE,))), {}),
    "dependencies-exist": (_parts(second=replace(_SECOND, depends_on_parts=(5,))), {}),
    "first-part-whole": (_parts(replace(_FIRST, depends_on_parts=(2,))), {}),
    "one-kept-part": (_parts(replace(_FIRST, issue=ISSUE), replace(_SECOND, issue=ISSUE)), {}),
    "no-circle": (
        _parts(replace(_FIRST, depends_on_parts=(2,)), replace(_SECOND, depends_on_parts=(1,))),
        {},
    ),
    "criteria-covered": (VALID, {"total_criteria": 5}),
    "target-rules-covered": (_parts(replace(_FIRST, rules=("R1",))), {"target_rules": ("R1", "R2")}),
    "only-target-rules": (_parts(replace(_FIRST, rules=("R9",))), {}),
}


def _check(proposal: SplitProposal, extra: dict[str, object]) -> None:
    arguments: dict[str, object] = {"issue": ISSUE, "total_criteria": 4, **extra}
    validate_proposal(proposal, **arguments)  # type: ignore[arg-type]


def test_the_valid_proposal_passes_every_rule() -> None:
    _check(VALID, {})


def test_every_rule_has_a_refusal_case() -> None:
    assert set(CASES) == set(PROPOSAL_RULES)


@pytest.mark.parametrize("rule", sorted(CASES))
def test_a_broken_rule_is_named_in_the_refusal(rule: str) -> None:
    proposal, extra = CASES[rule]
    with pytest.raises(SplitError) as refused:
        _check(proposal, extra)
    assert rule in refused.value.rules
    assert f"[rule: {rule}]" in str(refused.value)
    assert refused.value.step == "check the proposal"
