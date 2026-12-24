"""Each module's extra jobs by imports, changes on main and shared variables (issue #1697)."""

from __future__ import annotations

import ast
import pathlib
from typing import TYPE_CHECKING

from dev_org import quality_reading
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


_PAD = "\n".join(f"    x{i} = {i}" for i in range(40))
_LOAD = f"def load():\n{_PAD}\n    return 1\n"
_SHOW = f"def show():\n{_PAD}\n    return load()\n"


def _variable_jobs(root: Path, files: dict[str, str]) -> dict[str, object]:
    """The job measures of the one module ``work``, made of ``files`` under ``root``."""
    pkg = root / "dev_org" / "work"
    pkg.mkdir(parents=True)
    for name, text in files.items():
        (pkg / name).write_text(text)
    base = root / "dev_org"
    adapter = PythonAdapter()
    paths = adapter.files(base)
    inputs = quality_jobs.JobInputs(
        facts=[adapter.read(base, p) for p in paths], units=quality_python_jobs.file_units(base, paths)
    )
    return quality_jobs.module_jobs(inputs)["work"]


def test_splitting_a_file_in_two_keeps_the_extra_jobs(tmp_path: Path) -> None:
    whole = _variable_jobs(tmp_path / "whole", {"view.py": _LOAD + "\n\n" + _SHOW})
    split = _variable_jobs(
        tmp_path / "split",
        {"load.py": _LOAD, "show.py": "from dev_org.work.load import load\n\n\n" + _SHOW},
    )
    assert len(split["groups"]["by_variables"]) == len(whole["groups"]["by_variables"]) == 1
    assert split["extra_jobs"] == whole["extra_jobs"] == 0


def test_two_files_that_never_reach_each_other_are_two_jobs(tmp_path: Path) -> None:
    jobs = _variable_jobs(
        tmp_path,
        {"load.py": _LOAD, "show.py": "from pathlib import Path\n\n\n" + _SHOW.replace("load()", "Path()")},
    )
    assert jobs["groups"]["by_variables"] == [["work/load.py:load"], ["work/show.py:show"]]
    assert jobs["extra_jobs"] == 1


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


_SRC = pathlib.Path(__file__).resolve().parents[1] / "src" / "dev_org"


def test_the_delivery_module_job_sentence_is_its_own_first_line() -> None:
    sentence = quality_reading.job_sentence(_SRC, "core.delivery")
    assert sentence == "DeliveryRunner: one live delivery from a real issue to a real PR."


def test_the_report_and_tmux_job_sentences_are_whole() -> None:
    report = quality_reading.job_sentence(_SRC, "core.report")
    tmux = quality_reading.job_sentence(_SRC, "core.tmux")
    assert report.endswith("its shape, its numbers, its printed page and its two files.")
    assert tmux.endswith("dev-org's deliveries are shown in (spec/surfaces/tmux.md).")


def _unlabelled_packages() -> list[pathlib.Path]:
    """Every package whose guide has no ``Responsibility:`` label."""
    out = []
    for guide in sorted(_SRC.rglob("AGENTS.md")):
        lines = guide.read_text(encoding="utf-8").splitlines()
        if (guide.parent / "__init__.py").is_file() and not quality_python_jobs.agents_responsibility(lines):
            out.append(guide.parent)
    return out


def _docstring_line(package: pathlib.Path) -> str:
    tree = ast.parse((package / "__init__.py").read_text(encoding="utf-8"))
    doc = (ast.get_docstring(tree) or "").strip()
    return doc.splitlines()[0] if doc else ""


def test_a_module_without_the_label_takes_its_docstring_line() -> None:
    packages = _unlabelled_packages()
    assert _SRC / "core" / "delivery" in packages
    for package in packages:
        module = ".".join(package.relative_to(_SRC).parts)
        assert quality_reading.job_sentence(_SRC, module) == _docstring_line(package), module


def test_a_wrapped_line_that_begins_with_the_word_is_not_the_job_sentence(tmp_path: Path) -> None:
    module = tmp_path / "work"
    module.mkdir()
    (module / "AGENTS.md").write_text(
        "# Work\n\n## What it is for\n\nThe module map moves one\n"
        "responsibility at a time out of `__init__.py` into a small file of its own.\n",
        encoding="utf-8",
    )
    (module / "__init__.py").write_text('"""Work: carries one job from start to end."""\n', encoding="utf-8")
    assert quality_python_jobs.job_sentence(tmp_path, "work") == "Work: carries one job from start to end."


def test_a_responsibility_sentence_is_read_across_its_wrapped_lines() -> None:
    lines = [
        "# Report",
        "",
        "Responsibility: the report an iteration ends with (GEN-R6,",
        "GEN-R42) - its shape, in spec/report.md. It is core policy.",
        "More text.",
    ]
    sentence = quality_python_jobs.agents_responsibility(lines)
    assert sentence == "the report an iteration ends with (GEN-R6, GEN-R42) - its shape, in spec/report.md."
