"""Name each rule that decides whether a review amends the next mandate.

A review of a pull request changes the next attempt's mandate only when it
passes every rule. Each test below names one rule, shows that rule refusing
on its own, and the last test keeps the reader and its rules within the
complexity limit of 10 (issue #2364).
"""

from __future__ import annotations

import ast
import inspect

from dev_org.adapters.agents.quality_python import complexity
from dev_org.core.delivery.steps.delivery import merge_event
from dev_org.core.delivery.steps.delivery.merge_event import (
    REVIEW_RULES,
    refused_by,
    review_mandate_amendment,
)

COMPLEXITY_LIMIT = 10


def _passing(**change: object) -> dict[str, object]:
    """A review that passes every rule, with one field changed."""
    review: dict[str, object] = {"state": "CHANGES_REQUESTED", "user": "roy", "body": "Fix it"}
    review.update(change)
    return review


def test_the_rules_are_named_in_the_order_they_are_checked() -> None:
    assert [name for name, _check in REVIEW_RULES] == ["requests changes", "written by the operator"]


def test_rule_requests_changes_refuses_an_approval() -> None:
    review = _passing(state="APPROVED")
    assert refused_by(review, "roy") == "requests changes"
    assert review_mandate_amendment([review], operator_login="roy") == ""


def test_rule_requests_changes_refuses_a_review_with_no_state() -> None:
    review = _passing(state=None)
    assert refused_by(review, "roy") == "requests changes"
    assert review_mandate_amendment([review], operator_login="roy") == ""


def test_rule_requests_changes_is_checked_before_the_author() -> None:
    assert refused_by(_passing(state="COMMENTED", user="someone"), "roy") == "requests changes"


def test_rule_written_by_the_operator_refuses_someone_elses_review() -> None:
    review = _passing(user="someone")
    assert refused_by(review, "roy") == "written by the operator"
    assert review_mandate_amendment([review], operator_login="roy") == ""


def test_rule_written_by_the_operator_refuses_a_review_with_no_author() -> None:
    review = _passing(user=None)
    assert refused_by(review, "roy") == "written by the operator"
    assert review_mandate_amendment([review], operator_login="roy") == ""


def test_rule_written_by_the_operator_lets_any_author_pass_without_a_login() -> None:
    assert refused_by(_passing(user="someone")) is None


def test_a_review_passing_every_rule_amends_the_mandate() -> None:
    review = _passing()
    assert refused_by(review, "roy") is None
    assert review_mandate_amendment([review], operator_login="roy") == "Fix it"


def _complexities() -> dict[str, int]:
    tree = ast.parse(inspect.getsource(merge_event))
    funcs = [node for node in ast.walk(tree) if isinstance(node, ast.FunctionDef)]
    return {func.name: complexity(func) or 0 for func in funcs}


def test_the_review_and_its_rules_stay_within_the_complexity_limit() -> None:
    measured = _complexities()
    assert {"review_mandate_amendment", "refused_by"} <= measured.keys()
    too_complex = {name: cc for name, cc in measured.items() if cc > COMPLEXITY_LIMIT}
    assert too_complex == {}
