"""Risk classes are decided from paths and labels (t-GH-262).

The acceptance criteria for the epic task:

1. a versioned rules file maps paths and labels to classes; identity,
   secrets, policy, migrations, CI, and activation are high risk;
2. the class is recorded on the issue, in the PR's "Risk" section, and on
   events;
3. a model may raise it but never lower it;
4. high requires an independent review once issue #34 exists — no human gate
   until then.

The classifier itself is deterministic (a policy decision in the core, not a
board or engine fact), and the delivery runner surfaces the class in the PR
body's Risk section. The raise-only monotonic rule and the deferred
independent-review gate are the two behaviours a rule must guard, so each is
both written as a source rule and tested here by its own words.
"""

from __future__ import annotations

from dev_org.core.risk import (
    DEFAULT_RISK_RULES,
    RiskClassifier,
    effective,
    independent_review_required,
    risk_section,
)


def make() -> RiskClassifier:
    """A classifier at the built-in rules version."""
    return RiskClassifier()


def test_paths_and_labels_decide_a_change_risk_class() -> None:
    """The class is the highest one any matched path or label carries."""
    classifier = make()
    # A change that only touches documentation is low risk.
    assert classifier.classify(paths=("docs/README.md",), labels=()) == "low"
    # A change under the identity code path is high risk.
    assert classifier.classify(paths=("src/dev_org/identity/root.py",), labels=()) == "high"


def test_a_secret_policy_migration_ci_or_activation_path_is_high_risk() -> None:
    """One high-risk path marks the whole change high, whatever else it touches."""
    classifier = make()
    for path in (
        "src/dev_org/identity/root.py",
        "secrets/gateway.key",
        "src/dev_org/policy/engine.py",
        "migrations/0002_widen.sql",
        ".github/workflows/ci.yml",
        "src/dev_org/core/activation.py",
    ):
        # Even next to an ordinary low risk file, the high path decides.
        assert classifier.classify(paths=("docs/README.md", path), labels=()) == "high"


def test_a_label_alone_decides_a_high_risk_class() -> None:
    """A matching issue label marks the change high even with no path evidence."""
    classifier = make()
    assert classifier.classify(paths=("docs/README.md",), labels=("area:identity",)) == "high"
    assert classifier.classify(paths=("docs/README.md",), labels=("area:secrets",)) == "high"


def test_the_risk_class_is_recorded_with_its_rules_version() -> None:
    """The recorded class names the rules table that produced it."""
    section = risk_section("high", DEFAULT_RISK_RULES.version)
    assert "HIGH" in section
    assert DEFAULT_RISK_RULES.version in section


def test_a_model_may_raise_a_change_risk_class_but_never_lower_it() -> None:
    """A model's view can move the class up but never back down (issue #262)."""
    # A model that thinks a high change is low is ignored: high stays high.
    assert effective(decided="high", model_view="low") == "high"
    # A model that raises a decided low change up is honoured: low becomes high.
    assert effective(decided="low", model_view="high") == "high"
    # Equal classes keep the decided class.
    assert effective(decided="medium", model_view="medium") == "medium"


def test_a_change_stays_at_the_riskiest_class_it_ever_carried() -> None:
    """The record is monotonic: having been high, it can never read low again."""
    decided = "low"
    decided = effective(decided, model_view="high")
    assert decided == "high"
    # A later lower view does not walk the recorded class back down.
    assert effective(decided, model_view="low") == "high"


def test_a_high_risk_class_needs_an_independent_review_when_the_gate_exists() -> None:
    """High requires the independent review once issue #34 supplies it."""
    assert independent_review_required("high", gate=True) is True
    # Medium is never gated, once or now.
    assert independent_review_required("medium", gate=True) is False


def test_no_class_has_a_human_gate_before_the_gate_exists() -> None:
    """Until issue #34 exists, no high class triggers a gate (no human review)."""
    # The gate is off, so not even a high change is held up.
    assert independent_review_required("high", gate=False) is False
    assert independent_review_required("low", gate=False) is False
