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

Issue #2975 adds what changed inside a high-risk file: only types, imports,
docstrings and comments do not make the pull request high risk.
"""

from __future__ import annotations

import ast
from pathlib import Path
from typing import TYPE_CHECKING

import pytest

from dev_org.core import merge, pr_risk, risk
from dev_org.core.merge import PullRequest
from dev_org.core.merge.review_ask import review_comment
from dev_org.core.pr_risk import risk_facts
from dev_org.core.risk import (
    DEFAULT_RISK_RULES,
    RiskClassifier,
    effective,
    independent_review_required,
    risk_section,
)
from dev_org.loop_wiring.merge_pass import loop_merge_snapshots

if TYPE_CHECKING:
    from collections.abc import Sequence

    from dev_org.core.pr_risk import PrFileTexts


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


ACTIVATION = "src/dev_org/core/activation.py"

BEFORE = '''"""Activate a version."""

from typing import TYPE_CHECKING

if TYPE_CHECKING:
    from store import Store


class Service:
    limit: int = 3

    def start(self, store: Store, count: int) -> bool:
        """Start it."""
        tries = 0
        if count > self.limit:
            return False
        return store.start(tries)
'''


class _Texts:
    """A gateway that offers only the files' texts before and after a pull request."""

    def __init__(self, before: str, after: str) -> None:
        self.before, self.after = before, after
        self.asked: list[str] = []

    def pr_file_texts(self, *, pr: str, paths: Sequence[str]) -> dict[str, tuple[str, str]]:
        del pr
        self.asked += paths
        return dict.fromkeys(paths, (self.before, self.after))


def _facts(before: str, after: str, path: str = ACTIVATION) -> dict[str, object]:
    """The risk facts of a pull request that changes ``path`` and an ordinary file."""
    return risk_facts(_Texts(before, after), "7", paths=["docs/README.md", path], labels=[], body="")


def _edited(old: str, new: str) -> str:
    assert BEFORE.count(old) == 1
    return BEFORE.replace(old, new)


def test_a_parameter_type_in_activation_is_not_high_risk_but_a_condition_is() -> None:
    """Issue #2975, on the real file: its type changes freely, its decisions do not."""
    text = (Path(__file__).parent.parent / ACTIVATION).read_text(encoding="utf-8")
    typed = text.replace("store: ActivationEvents)", "store: object)")
    changed = text.replace("if not ", "if ", 1)
    assert text not in (typed, changed)
    assert _facts(text, typed) == {"risk": "low", "risk_rule": ""}
    assert _facts(text, changed)["risk"] == "high"


@pytest.mark.parametrize(
    ("old", "new"),
    [
        ("count: int", "count: float"),
        (" -> bool", " -> object"),
        ("tries = 0", "tries: int = 0"),
        ("limit: int", "limit: float"),
        ("from store import Store", "from store.other import Store, More"),
        ("if TYPE_CHECKING:\n    from store import Store\n", ""),
        ('"""Start it."""', '"""Start it now."""'),
        ('        """Start it."""\n', ""),
        ("return False", "return False  # too many"),
    ],
)
def test_types_imports_docstrings_and_comments_are_not_high_risk(old: str, new: str) -> None:
    """Issue #2975: a change of these alone is sorted as if the file were not high risk."""
    assert _facts(BEFORE, _edited(old, new)) == {"risk": "low", "risk_rule": ""}


@pytest.mark.parametrize(
    ("old", "new", "line"),
    [
        ("count > self", "count >= self", 15),
        ("limit: int = 3", "limit: int = 4", 10),
        ("limit: int = 3", "limit = 3", 10),  # a field with a type is not the same as one without
        ("count: int)", "count: int = 1)", 12),
        ("return store.start(tries)", "return store.start(0)", 17),
        ("        return store.start(tries)\n", "", 16),
        ("        tries = 0\n", "", 14),
        (
            '"""Activate a version."""\n',
            '"""Activate."""\nimport os\nos.abort()\n',
            2,
        ),  # the code uses the import
        ("return False", "return (", 16),  # not Python any more: compared line by line
    ],
)
def test_any_other_change_stays_high_risk_and_names_its_line(old: str, new: str, line: int) -> None:
    """Issue #2975: the first line that does more than types and words is the one named."""
    facts = _facts(BEFORE, _edited(old, new))
    assert facts["risk"] == "high"
    assert str(facts["risk_rule"]).endswith(f"its first changed line that counts is {line}")


CHECKED = (
    "from dev_org.identity.check import verify\n\n\ndef enter(key: str) -> bool:\n    return verify(key)\n"
)


def _judged(before: str, after: str) -> str:
    """The risk class, and the line that set it when the class is high."""
    facts = _facts(before, after)
    return f"{facts['risk']} {str(facts['risk_rule']).rpartition(' ')[2]}".strip()


def test_an_import_that_swaps_the_function_the_code_calls_stays_high_risk() -> None:
    """Issue #2975: every line that uses the name is the same, yet another function runs."""
    assert _judged(CHECKED, CHECKED.replace("identity.check", "identity.lenient")) == "high 1"


@pytest.mark.parametrize(
    ("before", "after", "judged"),
    [
        ("import a.b\na.b.go()\n", "import c as a\na.b.go()\n", "high 1"),
        ("from a import go\n__all__ = ['go']\n", "from b import go\n__all__ = ['go']\n", "high 1"),
        ("from a import go as go\n", "from b import go as go\n", "high 1"),
        ("from a import *\n", "from b import *\n", "high 1"),
        ("from a import x\nx()\n", "if TYPE_CHECKING:\n    from a import x\nx()\n", "high 1"),
        ("from a import x\nx()\n", "from a import x, T\nt: T\nx()\n", "high 2"),  # a new bare name is code
        ("from a import x\nt: X\nx()\n", "from a import T, x\nt: T\nx()\n", "low"),
        ("import a.b\nt: a.b.T\n", "import a.c\nt: a.c.T\n", "low"),
    ],
)
def test_an_import_counts_when_code_uses_its_name(before: str, after: str, judged: str) -> None:
    """Issue #2975: a name used only in types, or not at all, does not count."""
    assert _judged(before, after) == judged


def test_a_pydantic_field_type_stays_high_risk() -> None:
    """Issue #2975: such a type is the check that runs on every value."""
    model = "from pydantic import BaseModel\n\n\nclass Grant(BaseModel):\n    limit: int\n"
    assert _judged(model, model.replace("limit: int", "limit: float")) == "high 5"


@pytest.mark.parametrize(
    ("before", "after"),
    [
        ("def go(a: int): ...\n", "def go(a: Annotated[int, limit]): ...\n"),
        ("def go(a: Option(1)): ...\n", "def go(a: Option(2)): ...\n"),
        ("def go() -> int: ...\n", "def go() -> typing.Annotated[int, limit]: ...\n"),
        ("async def go() -> int: ...\n", "async def go() -> 'Field': ...\n"),
        ("class A:\n    b: int = 1\n", "class A:\n    b: ClassVar[int] = 1\n"),
        ("class A:\n    b: int = 1\n", "class A:\n    b: 'InitVar[int]' = 1\n"),
        ("class A:\n    b: int\n", "class A:\n    b: KW_ONLY\n"),
        ("from t import List as L\nb: L[int]\n", "from t import ClassVar as L\nb: L[int]\n"),
        (
            "class A(Base):\n    def go(self, a: int): ...\n",
            "class A(Base):\n    def go(self, a: str): ...\n",
        ),
        ("class A(metaclass=M):\n    b: int\n", "class A(metaclass=M):\n    b: str\n"),
    ],
)
def test_a_type_that_can_change_what_runs_stays_high_risk(before: str, after: str) -> None:
    """Issue #2975: a call, a name that acts, or a base class that may read the type."""
    assert _facts(before, after)["risk"] == "high"


@pytest.mark.parametrize("base", ["", "(object)", "(Protocol)", "(typing.Protocol[T])"])
def test_a_type_in_a_class_with_no_reader_of_types_is_not_high_risk(base: str) -> None:
    """Issue #2975: these bases never look at the types below them."""
    text = f"class A{base}:\n    b: int\n"
    assert _judged(text, text.replace("int", "str")) == "low"


def test_a_store_narrowed_to_what_a_service_needs_is_not_high_risk() -> None:
    """Issue #2975, the change that started it: a field and a parameter ask for less of the store."""
    before = (
        "from dataclasses import dataclass\n\nfrom dev_org.state.store import Store\n\n\n"
        "@dataclass\nclass Service:\n    store: Store\n\n\n"
        "def build(store: Store) -> Service:\n    return Service(store)\n"
    )
    after = before.replace("dev_org.state.store import Store", "dev_org.core.events import Events")
    after = after.replace("store: Store", "store: Events")
    assert after.count("Events") == 3
    assert _judged(before, after) == "low"


def test_a_file_that_is_not_python_counts_from_its_first_changed_line() -> None:
    """dev-org cannot tell what a line of another file means, so each one counts."""
    facts = _facts("a: 1\nb: 2\n", "a: 1\nb: 3\n", "policy/rules.yml")
    assert facts["risk"] == "high"
    assert str(facts["risk_rule"]).endswith("is 2")


class _Unreachable(_Texts):
    """A gateway whose read fails."""

    def pr_file_texts(self, *, pr: str, paths: Sequence[str]) -> dict[str, tuple[str, str]]:
        raise RuntimeError(pr, paths)


@pytest.mark.parametrize("reader", [_Unreachable("", ""), _Texts("", ""), _Texts(BEFORE, BEFORE)])
def test_a_change_that_cannot_be_read_stays_high_risk(reader: PrFileTexts) -> None:
    """A failed read, or texts that show no change, explain nothing: the path alone decides."""
    facts = risk_facts(reader, "7", paths=[ACTIVATION], labels=[], body="")
    assert facts["risk"] == "high"
    assert "no changed line of it could be read" in str(facts["risk_rule"])


def test_a_type_only_file_does_not_lower_what_a_label_or_the_text_says() -> None:
    """Only the file stops counting; a high-risk label still decides."""
    gateway = _Texts(BEFORE, _edited("count: int", "count: float"))
    facts = risk_facts(gateway, "7", paths=[ACTIVATION], labels=["area:policy"], body="")
    assert facts == {"risk": "high", "risk_rule": "the label `area:policy` contains `policy`"}


class _Board(_Texts):
    """GitHub as the loop reads it: one pull request, in the activation file."""

    def branch_protection(self) -> dict[str, object]:
        return {}

    def list_open_prs(self) -> list[dict[str, object]]:
        return [{"number": 7, "labels": [], "head_sha": "head"}]

    def pr_reviews(self, *, pr: str) -> list[dict[str, object]]:
        del pr
        return []

    def pr_files(self, *, pr: str) -> list[str]:
        del pr
        return ["docs/README.md", ACTIVATION]


def test_the_risk_section_names_the_file_and_the_first_changed_line() -> None:
    """Issue #2975: the owner who must review it reads where to look, from the loop's own facts."""
    board = _Board(BEFORE, _edited("count > self", "count >= self"))
    (snapshot,) = loop_merge_snapshots(board)  # type: ignore[arg-type]
    assert board.asked == [ACTIVATION]  # an ordinary file is never fetched
    pr = PullRequest(number="7", risk=str(snapshot["risk"]), risk_rule=str(snapshot["risk_rule"]))
    assert (
        f"## Risk\n\nRisk class: **HIGH** (rules {DEFAULT_RISK_RULES.version}). The rule that set it: "
        f"the path `{ACTIVATION}` contains `activation`, and its first changed line that counts is 15."
    ) in review_comment(pr, "no review exists")


def test_the_risk_helpers_live_in_core_risk_and_merge_still_re_exports_them() -> None:
    """Issue #4279: the label, declaration and ordering helpers are risk policy, kept in ``core.risk``."""
    for name in ("risk_from_labels", "risk_from_declaration", "higher_risk"):
        helper = getattr(risk, name)
        assert helper.__module__ == "dev_org.core.risk"
        assert getattr(merge, name) is helper
    assert merge.higher_risk("medium", merge.risk_from_labels(["risk:high"])) == "high"


def _imports(source: str) -> set[str]:
    """The ``dev_org`` modules one source file imports, read from its syntax tree."""
    tree = ast.parse(Path(source).read_text(encoding="utf-8"))
    found = {n.module for n in ast.walk(tree) if isinstance(n, ast.ImportFrom) and n.module}
    found |= {a.name for n in ast.walk(tree) if isinstance(n, ast.Import) for a in n.names}
    return {name for name in found if name.startswith("dev_org")}


def test_the_pull_request_risk_reads_core_risk_never_the_merge_package() -> None:
    """Issue #4279: ``core.pr_risk`` no longer leans on the less stable merge package."""
    imported = _imports(pr_risk.__file__)
    assert "dev_org.core.risk" in imported
    assert not any(name.startswith("dev_org.core.merge") for name in imported)


def test_core_risk_imports_nothing_from_the_merge_package() -> None:
    """Issue #4279: the merge package imports ``core.risk``, so the reverse edge would close a cycle."""
    assert not any(name.startswith("dev_org.core.merge") for name in _imports(risk.__file__))
