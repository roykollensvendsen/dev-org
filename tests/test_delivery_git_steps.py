"""The delivery runner's git steps live in their own mixin file (issue #2247)."""

from __future__ import annotations

import pytest

from dev_org.core.delivery import DeliveryRunner
from dev_org.core.delivery.git_steps import GitStepsMixin

GIT_STEPS = (
    "_push",
    "_head",
    "_keep_partial_tag",
    "_end_leftover_processes_in_folder",
    "_changed_paths",
    "_git",
    "_git_at",
    "_git_bin",
    "_active_dir",
)


def test_the_runner_inherits_its_git_steps_from_the_mixin() -> None:
    assert GitStepsMixin in DeliveryRunner.__mro__


@pytest.mark.parametrize("name", GIT_STEPS)
def test_each_git_step_is_defined_in_the_mixin_and_not_on_the_runner(name: str) -> None:
    assert name in GitStepsMixin.__dict__
    assert name not in DeliveryRunner.__dict__
