"""The iteration report: the share that ends partial, by criteria count.

src/dev_org/core/generation/build/iteration_report.py counts one iteration's deliveries
by the size of the issue they delivered (BOARD-R26): the share that
ended ``partial`` for issues with two criteria and for those with
three. The report only reads; the BOARD-R5 limits it reports on stand
until a person judges the report and moves them in the one place that
enforces them.
"""

from __future__ import annotations

import pytest

from dev_org.core.generation.build.iteration_report import DeliveryOutcome, build_iteration_report
from dev_org.core.plan.slices.split import MAX_CRITERIA, MIN_CRITERIA


def _outcomes() -> tuple[DeliveryOutcome, ...]:
    """Iteration 1 deliveries, plus rows the report must leave out."""
    return (
        # Two criteria: 4 deliveries, 1 partial.
        DeliveryOutcome(iteration="Iteration 1", criteria_count=2, ended_partial=True),
        DeliveryOutcome(iteration="Iteration 1", criteria_count=2, ended_partial=False),
        DeliveryOutcome(iteration="Iteration 1", criteria_count=2, ended_partial=False),
        DeliveryOutcome(iteration="Iteration 1", criteria_count=2, ended_partial=False),
        # Three criteria: 2 deliveries, 1 partial.
        DeliveryOutcome(iteration="Iteration 1", criteria_count=3, ended_partial=True),
        DeliveryOutcome(iteration="Iteration 1", criteria_count=3, ended_partial=False),
        # Another iteration, and a large slice outside the two buckets.
        DeliveryOutcome(iteration="Iteration 2", criteria_count=2, ended_partial=True),
        DeliveryOutcome(iteration="Iteration 1", criteria_count=4, ended_partial=True),
    )


def test_the_report_gives_the_partial_share_for_two_and_for_three_criteria() -> None:
    report = build_iteration_report(_outcomes(), "Iteration 1")

    two = report.share_for(2)
    assert (two.deliveries, two.partial) == (4, 1)
    assert two.share == pytest.approx(0.25)

    three = report.share_for(3)
    assert (three.deliveries, three.partial) == (2, 1)
    assert three.share == pytest.approx(0.5)


def test_the_rendered_report_names_each_share_and_how_the_limits_move() -> None:
    text = build_iteration_report(_outcomes(), "Iteration 1").render()

    assert "Iteration 1" in text
    assert "2 criteria: 1 of 4 deliveries ended partial (25%)." in text
    assert "3 criteria: 1 of 2 deliveries ended partial (50%)." in text
    assert "change only from a report like this one" in text


def test_an_empty_bucket_says_so_instead_of_guessing_a_share() -> None:
    report = build_iteration_report(_outcomes(), "Iteration 9")

    assert report.share_for(2).share is None
    assert report.share_for(3).deliveries == 0
    text = report.render()
    assert "2 criteria: no deliveries." in text
    assert "3 criteria: no deliveries." in text


def test_building_the_report_moves_no_limit() -> None:
    before = (MIN_CRITERIA, MAX_CRITERIA)
    build_iteration_report(_outcomes(), "Iteration 1").render()
    assert (MIN_CRITERIA, MAX_CRITERIA) == before == (2, 3)


def test_a_delivery_without_an_iteration_belongs_to_no_report() -> None:
    outcomes = (DeliveryOutcome(iteration=None, criteria_count=2, ended_partial=True),)
    report = build_iteration_report(outcomes, "Iteration 1")
    assert report.share_for(2).deliveries == 0


def test_a_criteria_count_below_one_is_refused() -> None:
    with pytest.raises(ValueError, match="criteria_count"):
        DeliveryOutcome(iteration="Iteration 1", criteria_count=0, ended_partial=False)
