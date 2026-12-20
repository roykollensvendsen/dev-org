"""Each module's extra jobs by imports, changes on main and shared variables (issue #1697)."""

from __future__ import annotations

import ast
from typing import TYPE_CHECKING

from dev_org.agents import quality_python_jobs
from dev_org.agents.quality_python import PythonAdapter
from dev_org.core.quality import jobs as quality_jobs

if TYPE_CHECKING:
    from pathlib import Path

_HALF = '''
STORE_{n} = {{}}


def put_{n}(key, value):
    """Put a value."""
{body}
    STORE_{n}[key] = value


def get_{n}(key):
    return STORE_{n}.get(key)
'''


def _half(n: str) -> str:
    body = "\n".join(f"    x{i} = {i}" for i in range(40))
    return _HALF.format(n=n, body=body)


def _fixture(root: Path) -> Path:
    pkg = root / "dev_org" / "split"
    pkg.mkdir(parents=True)
    (pkg / "__init__.py").write_text('"""Keep orders and also send mail."""\n')
    (pkg / "orders.py").write_text(_half("a"))
    (pkg / "mail.py").write_text(_half("b"))
    (pkg / "orders_view.py").write_text("from dev_org.split.orders import get_a\n")
    (pkg / "both.py").write_text(_half("a") + _half("b"))
    return root / "dev_org"


def test_extra_jobs_are_the_most_groups_less_one(tmp_path: Path) -> None:
    root = _fixture(tmp_path)
    adapter = PythonAdapter()
    paths = adapter.files(root)
    commits = [{"split/orders.py", "split/orders_view.py"}] * 2 + [{"split/mail.py"}] * 2
    commits += [{f"split/f{i}.py" for i in range(30)} | {"split/orders.py", "split/mail.py"}] * 3
    inputs = quality_jobs.JobInputs(
        facts=[adapter.read(root, p) for p in paths],
        units=quality_python_jobs.file_units(root, paths),
        commits=commits,
        sentences={"split": quality_python_jobs.job_sentence(root, "split")},
    )
    jobs = quality_jobs.module_jobs(inputs)["split"]
    groups = jobs["groups"]
    # by imports: orders+orders_view joined; mail and both stand alone
    assert len(groups["by_imports"]) == 3
    # by changes: bulk commits are left out, so orders+view and mail are two reasons
    assert groups["by_changes"] == [["split/orders.py", "split/orders_view.py"], ["split/mail.py"]]
    # by shared variables: two halves per file of 40+ lines, the two halves of both.py stay apart
    assert len(groups["by_variables"]) == 4
    assert ["split/both.py:get_b", "split/both.py:put_b"] in groups["by_variables"]
    assert jobs["mixed_words"] == ["also", "and"]
    assert jobs["extra_jobs"] == 3


def test_small_groups_and_one_group_mean_no_extra_job() -> None:
    tree = ast.parse("X = 1\n\ndef a():\n    return X\n\ndef b():\n    return a()\n")
    assert quality_jobs.variable_groups(quality_python_jobs.units(tree)) == []
    assert quality_jobs.extra_jobs(0, 1, 0) == 0


def test_methods_sharing_a_field_are_one_group() -> None:
    body = "\n".join(f"        y{i} = {i}" for i in range(40))
    code = (
        f"class C:\n    def a(self):\n{body}\n        self.v = 1\n\n    def b(self):\n        return self.v\n"
    )
    groups = quality_jobs.variable_groups(quality_python_jobs.units(ast.parse(code)))
    assert groups == [["C.a", "C.b"]]


def test_the_system_and_each_layer_get_a_responsibility_grade_from_extra_jobs() -> None:
    doc = {
        "system": {"grades": {"size": "A"}},
        "layers": [{"layer": "core", "grades": {}}, {"layer": "tui", "grades": {}}],
        "modules": [
            {"module": "a", "layer": "core"},
            {"module": "b", "layer": "core"},
            {"module": "c", "layer": "tui"},
        ],
    }
    jobs = {"a": {"extra_jobs": 4}, "b": {"extra_jobs": 3}, "c": {"extra_jobs": 0}}
    quality_jobs.attach(doc, jobs)
    assert doc["system"]["grades"] == {"size": "A", "responsibility": "D"}
    assert doc["system"]["extra_jobs"] == 7
    assert [layer["grades"]["responsibility"] for layer in doc["layers"]] == ["D", "A"]
