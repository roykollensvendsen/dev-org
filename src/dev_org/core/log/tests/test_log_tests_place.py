"""The journal's tests lie beside the code they test, not in the shared folder (issue #6091).

The journal's own tests lie here. The exporter's tests lie with the state
module, because the exporter is that module's code (issue #5765 moved both).
"""

from __future__ import annotations

from pathlib import Path

from dev_org.commands import tests_owners

HERE = Path(__file__).parent
ROOT = HERE.parents[4]
STATE_TESTS = ROOT / "src" / "dev_org" / "state" / "tests"
MOVED = {
    "test_log.py": HERE,
    "test_log_guide.py": HERE,
    "test_log_module_uses.py": HERE,
    "test_log_exporter.py": STATE_TESTS,
}


def test_no_moved_log_test_is_back_in_the_shared_folder() -> None:
    paths = {entry["path"] for entry in tests_owners.report(ROOT)["files"]}
    back = sorted(paths & {f"tests/{name}" for name in MOVED})
    assert back == [], f"move these back beside the code they test: {back}"
    missing = sorted(name for name, folder in MOVED.items() if not (folder / name).is_file())
    assert missing == [], f"these moved journal tests are gone: {missing}"
