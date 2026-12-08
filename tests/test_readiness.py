"""The delivery's readiness gates (DEL-R33, DEL-R34, DEL-R39).

``dev_org.core.readiness`` decides whose text reaches the engine and when a
delivery is refused before any engine runs. These tests prove: a ``ready`` that
came from anyone but the operator or dev-org refuses with ``untrusted_text``; a
body edited by anyone else refuses the same way; a body edited by the operator
is trusted; a dry run gives the same reason (``would be refused``); and an
issue that is not ready is refused as ``not_ready``.
"""

from __future__ import annotations

from dev_org.core.board import BoardIssue
from dev_org.core.readiness import (
    REASON_NOT_READY,
    REASON_UNTRUSTED_TEXT,
    IssueTrust,
    dry_run_words,
    ready_gate,
    text_trust,
)
from dev_org.service import _issue_text_refusal


def test_ready_by_the_operator_is_trusted() -> None:
    trust = IssueTrust(ready_by="operator", editors=())
    assert text_trust(trust) is None


def test_ready_by_dev_org_is_trusted_for_an_approved_split() -> None:
    trust = IssueTrust(ready_by="dev-org", editors=())
    assert text_trust(trust) is None


def test_ready_by_anyone_else_is_untrusted_text() -> None:
    for stranger in ("someone", "a-bot", "contributor-7", ""):
        trust = IssueTrust(ready_by=stranger, editors=())
        refusal = text_trust(trust)
        assert refusal is not None
        assert refusal.reason == REASON_UNTRUSTED_TEXT


def test_no_trust_facts_refuse_unknown_text() -> None:
    """No source of who set ready: the text is refused, never assumed safe."""
    refusal = text_trust(None)
    assert refusal is not None
    assert refusal.reason == REASON_UNTRUSTED_TEXT


def test_a_body_edited_by_someone_else_is_untrusted() -> None:
    trust = IssueTrust(ready_by="operator", editors=("someone",))
    refusal = text_trust(trust)
    assert refusal is not None
    assert refusal.reason == REASON_UNTRUSTED_TEXT
    assert "someone" in refusal.why


def test_a_body_edited_by_dev_org_is_trusted() -> None:
    trust = IssueTrust(ready_by="operator", editors=("dev-org",))
    assert text_trust(trust) is None


def test_an_edit_by_the_operator_after_ready_is_still_trusted() -> None:
    trust = IssueTrust(ready_by="operator", editors=("operator",))
    assert text_trust(trust) is None


def test_an_unready_issue_is_not_ready_before_trust() -> None:
    refusal = ready_gate(ready=False, trust=IssueTrust(ready_by="operator"))
    assert refusal is not None
    assert refusal.reason == REASON_NOT_READY


def test_ready_gate_combines_ready_and_trust() -> None:
    assert ready_gate(ready=True, trust=IssueTrust(ready_by="operator")) is None
    untrusted = ready_gate(ready=True, trust=IssueTrust(ready_by="stranger"))
    assert untrusted is not None
    assert untrusted.reason == REASON_UNTRUSTED_TEXT


def test_dry_run_keeps_the_reason_and_changes_only_the_frame() -> None:
    # DEL-R34: the same verdict and reason; only "would be" instead of "was".
    assert dry_run_words(REASON_UNTRUSTED_TEXT) == ("would be refused: untrusted_text")


def _issue(*, ready_by_operator: bool, edited_by_other: bool) -> BoardIssue:
    """One board issue with the trust facts of DEL-R39 set."""
    return BoardIssue(
        external_id="11",
        title="t",
        labels=frozenset({"ready"}),
        body="",
        ready_by_operator=ready_by_operator,
        edited_by_other=edited_by_other,
    )


def test_the_seamed_entry_refuses_a_strangers_ready() -> None:
    """Why the delivery entry maps one issue's trust to the untrusted reason."""
    refusal = _issue_text_refusal(_issue(ready_by_operator=False, edited_by_other=False))
    assert refusal is not None
    assert refusal.reason == REASON_UNTRUSTED_TEXT


def test_the_seamed_entry_refuses_a_body_edited_by_someone_else() -> None:
    refusal = _issue_text_refusal(_issue(ready_by_operator=True, edited_by_other=True))
    assert refusal is not None
    assert refusal.reason == REASON_UNTRUSTED_TEXT


def test_the_seamed_entry_trusts_the_operators_ready() -> None:
    """An issue ready by the operator and not edited by anyone else is trusted."""
    assert _issue_text_refusal(_issue(ready_by_operator=True, edited_by_other=False)) is None
